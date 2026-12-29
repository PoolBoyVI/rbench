# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""A site that runs Forgejo or Gitea, such as codefloe.com: github.Client's methods for it.

github.site(repo) makes one client for each site. It asks the site's public API (https://<host>/api/v1) and its git,
without an account, and reads none of its web pages.

rbench knows none of these sites, so their files are treated otherwise than GitHub's:

- A release's file may lie on another host than the site: the site then sends rbench on to it. file_hosts() asks the
  site which hosts a download would use, the user reads them and agrees, and the download uses exactly these. Where it
  needs another one, HostsNeeded says which, and nothing is read from there.
- The API gives a file's size and no SHA-256. When the release has a checksum file, the file must agree with it, or it
  is not used (expected_sha256).
- A site that says "too many requests" (429) is not asked again for a while, and a download it stops is not taken up
  again. One that sends its answers slowly is waited for only so long (Forge._in_time).
- What a site names a release or a file is shown to the user: a name that is no short, plain text is left out (_plain).
- projects() reads the site's own list of its projects, a page at a time, for a user who looks for a runner there. The
  site can sort it and look for one word. It cannot leave out projects without releases: whoever shows the list does.

Standard library only.
"""
import base64
import datetime
import io
import re
import threading
import time
import urllib.parse
import zipfile

from . import fetch, github, unpack

WAY_OUT = "Download the runner's Windows zip yourself, unpack it, and add its program with Pick program."
QUIET_S = 60                    # a site that says 429 is left alone this long, or as long as it asks for
MAX_QUIET_S = 3600
ANSWER_S = 60                   # an answer of a site is there whole by then, or rbench stops waiting for it
MAX_NAME_CHARS = 120            # of a tag and of a file
MAX_FILE_BYTES = unpack.MAX_BYTES       # what a zip may hold: a larger file is not downloaded
TREE_PAGE = 1000
MAX_TREE_PAGES = 30
PROJECTS_PAGE = 50              # the most that such a site puts into one answer, unless it was set up otherwise
MAX_ABOUT_CHARS = 200           # of what a project says of itself
# How a copy says so itself: a site does not always keep it as a mirror, which its answers would name.
COPY = re.compile(r"(?i)(\w+ )?read-only copy of |.*\bmirror of (https?://)?[\w-]+(\.[\w-]+)+/")
SORTS = {"updated": ("updated", "desc"), "stars": ("stars", "desc"), "name": ("alpha", "asc")}     # sort, order
VERSION = re.compile(r"^\d+\.\d+")


class NotForge(github.GitHubError):
    """A site that rbench cannot look into. extra tells the page to offer the way out."""
    extra = {"way": "pick"}


class HostsNeeded(github.GitHubError):
    """The user has not agreed to all the hosts that serve a release's file. question: what the page asks with."""

    def __init__(self, site, release, asset, hosts):
        super().__init__("%s of %s comes from %s, and you have not agreed to that yet, so nothing was downloaded. "
                         "Start it again and rbench asks you" % (asset["name"], release["tag"], in_words(hosts)))
        self.question = {"hosts": list(hosts), "tag": release["tag"], "asset": asset["name"], "site": site}


def in_words(names):
    names = list(names)
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _seconds(headers):
    """The seconds a site asks to wait (Retry-After), or None."""
    text = str(headers.get("retry-after") or "").strip()
    return int(text) if re.fullmatch("[0-9]{1,8}", text) else None


def _plain(name):
    """Whether what a site names a release or a file can be shown: a short text without line breaks and without
    characters that are not seen, such as one that turns the writing direction."""
    return isinstance(name, str) and 0 < len(name) <= MAX_NAME_CHARS and name.isprintable()


def _short(text):
    """What a project says of itself, as one short line without the characters that _plain does not take."""
    line = " ".join("".join(char if char.isprintable() else " " for char in text[:10 * MAX_ABOUT_CHARS]).split())
    return line if len(line) <= MAX_ABOUT_CHARS else line[:MAX_ABOUT_CHARS].rstrip() + "..."


def _count(number):
    if type(number) is not int or not 0 <= number < 1e9:
        raise ValueError("no count: %r" % (number,))
    return number


def _utc(text):
    """A time of an answer, which a site may write in a time zone of its own, as rbench writes one."""
    try:
        at = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        return (at - at.utcoffset()).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
    except OverflowError:
        raise ValueError("no time: %s" % text) from None


class Forge(github.Client):
    accept = {"Accept": "application/json"}
    page_size = "limit"

    def __init__(self, host, timeout=fetch.TIMEOUT_S):
        super().__init__(api="https://%s/api/v1" % host, web="https://%s" % host, cache_dir=None, timeout=timeout)
        self.name = host
        self._met = False
        self._quiet_until = self._quiet_words = None

    # ---- requests
    def _in_time(self, work, cancel=None):
        """What work(stop) gives, a request on a thread of its own: at most ANSWER_S, and until a cancel. The time-out
        of a request counts only between two bytes, so a site that sends one now and then would hold rbench without
        end. The thread that is left behind ends at the next byte (stop)."""
        done, stop = [], threading.Event()

        def run():
            try:
                done.append((work(stop), None))
            except Exception as error:
                done.append((None, error))
        thread = threading.Thread(target=run, name="rbench-site", daemon=True)
        thread.start()
        for _tenth in range(ANSWER_S * 10):
            thread.join(0.1)
            if done or fetch.is_cancelled(cancel):
                break
        stop.set()
        fetch.check_cancel(cancel)
        if not done:
            raise github.Unreachable("%s takes too long to answer: rbench stopped waiting after %d seconds. Try again "
                                     "later" % (self.name, ANSWER_S))
        [(found, error)] = done
        if error is not None:
            raise error
        return found

    def _request(self, url, hosts, **options):
        """The site's answer with its whole body, which is read here because that too takes the time it takes."""
        if self._quiet_until is not None and time.monotonic() < self._quiet_until:
            raise self._quiet_words()

        def ask(stop):
            response = fetch.request(url, hosts, timeout=self.timeout, cancel=stop, **options)
            try:
                body = fetch.read_capped(response, github.MAX_REFS_BYTES, stop)
            finally:
                response.close()
            return fetch.Response(response.status, response.headers, response.url, io.BytesIO(body), response.reason)
        try:
            response = self._in_time(ask)
        except fetch.HostRefused as error:
            raise github.ApiError("%s sends rbench on to another place (%s), and rbench does not follow. If the "
                                  "project has moved, look for its new address there"
                                  % (self.name, fetch.strip_query(error.url))) from None
        if response.status == 429:
            wait = _seconds(response.headers)
            until = time.time() + max(QUIET_S, wait) if wait and wait <= MAX_QUIET_S else None
            self._quiet_until = time.monotonic() + max(QUIET_S, min(wait or 0, MAX_QUIET_S))
            self._quiet_words = lambda: github.RateLimited(until, None, 429, self.name)
        return response

    def error(self, status, headers, body, what):
        if status == 429:
            return self._quiet_words()
        if status in (401, 403):
            return NotForge("%s does not show %s to rbench, which has no account there (%d). %s"
                            % (self.name, what, status, WAY_OUT), status)
        return super().error(status, headers, body, what)

    def meet(self):
        """Raise unless the site answers as Forgejo or Gitea. It is asked once as long as rbench runs."""
        if self._met:
            return
        try:
            data = self.get_json("/version", "its projects")
        except github.NotFound:
            data = None
        except github.ApiError as error:
            if error.status is None or error.status >= 500:         # sent elsewhere, or down: its kind is not known
                raise
            data = None
        if not isinstance(data, dict) or not VERSION.match(str(data.get("version") or "")):
            raise NotForge("%s does not answer as a site that runs Forgejo or Gitea. rbench can look only into those "
                           "and into GitHub. %s" % (self.name, WAY_OUT))
        self._met = True

    def _unreadable(self):
        return github.ApiError("%s sent an answer that rbench cannot read" % self.name)

    def _read(self, call, *args):
        """What `call` reads from an answer; one sentence when the answer is not built as such an answer is."""
        try:
            return call(*args)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise self._unreadable() from None

    def repo_info(self, repo):
        return dict(self._read(super().repo_info, repo), repo=repo)

    def refuse_moved(self, repo):
        """rbench's own requests follow the site to a project's new name, and git is told to follow nothing."""
        now = self._read(super().repo_info, repo)["repo"]
        if not _plain(now):
            raise self._unreadable()
        if now.casefold() != github.path_of(repo).casefold():
            raise github.ApiError("this project has another name on %s now, and git does not find it under the old "
                                  "one. Its address is https://%s/%s" % (self.name, self.name, now))

    def ls_remote(self, repo):
        return dict(super().ls_remote(repo), repo=repo)

    def record(self, item):
        """The release of an answer; its tag is "" when it is not to be shown (_plain). A digest that the site may name
        is no check of rbench's (github.checksum_sources would call it GitHub's), and a size of 0 is the one of a file
        that lies elsewhere: it is not known. Of several files with one name the first counts, which is the one that
        the name asks for."""
        release, files = github.release_record(item), {}
        for asset in release["assets"]:
            if _plain(asset["name"]):
                size = asset["size"] if isinstance(asset["size"], int) and asset["size"] > 0 else None
                files.setdefault(asset["name"].casefold(),
                                 dict(asset, digest=None, sha256=None, size=size, url=str(asset["url"])))
        return dict(release, tag=release["tag"] if _plain(release["tag"]) else "", assets=list(files.values()))

    def releases(self, repo, include_pre=False):
        return [release for release in self._read(super().releases, repo, include_pre) if release["tag"]]

    def release(self, repo, tag):
        found = self._read(super().release, repo, tag)
        if not found["tag"]:
            raise self._unreadable()
        return found

    def latest_tag(self, repo):
        """The newest stable release's tag, for one API request; None when the repository has no such release."""
        path = github.path_of(repo)
        try:
            data = self.get_json("/repos/%s/releases/latest" % path, path)
        except github.NotFound:                 # the same answer for no release and for no repository
            self.get_json("/repos/%s" % path, path)
            return None
        tag = data.get("tag_name") if isinstance(data, dict) else None
        return tag if _plain(tag) else None

    # ---- finding a project
    def projects(self, words="", sort="updated", page=1, word=""):
        """One page of the site's public projects: {projects: [_project's], read, total, more, word}. Of several words
        the site is asked for one (word), and the others are looked for here: for the longest, and when nothing that it
        finds has them all, for the second longest. A site looks into names, topics and what projects say of
        themselves, not at who owns a project, and the longest word may be an owner's name. For a later page the caller
        names the word of the first one. read counts what the site sent, with what is left out; total is how many the
        site has for that word (None: it does not say), and more is whether there is another page."""
        self.meet()
        words = words.lower().replace(",", " ").split()             # to the site a comma means "or"
        for asked in [word] if word else sorted(dict.fromkeys(words), key=len, reverse=True)[:2] or [""]:
            found = self._found(asked, [other for other in words if other != asked], sort, page)
            if found["projects"] or found["more"]:
                break
        return found

    def _found(self, word, others, sort, page):
        by, order = SORTS[sort]
        asked = {"limit": PROJECTS_PAGE, "page": page, "sort": by, "order": order}
        if word:
            asked.update(q=word, includeDesc="true")
        headers = {}
        data = self.get_json("/repos/search?" + urllib.parse.urlencode(asked), "its projects", headers)
        items = self._read(lambda: (data["data"] or [])[:PROJECTS_PAGE])
        found = [self._read(self._project, item) for item in items
                 if not others or self._read(self._has, item, others)]
        total = str(headers.get("x-total-count") or "")
        return {"site": self.name, "word": word, "projects": [project for project in found if project],
                "read": len(items), "total": int(total) if re.fullmatch("[0-9]{1,9}", total) else None,
                "more": bool(items) and 'rel="next"' in str(headers.get("link") or "")}

    @staticmethod
    def _has(item, words):
        text = " ".join([item["full_name"], item["description"] or ""] + (item.get("topics") or [])).lower()
        return all(word in text for word in words)

    def _project(self, item):
        """A project as the list shows it; None when rbench could not look it up under the name that the site gives."""
        name = item["full_name"]
        try:
            repo = github.parse_repo("https://%s/%s" % (self.name, name))
        except github.BadRepo:
            return None
        if not _plain(name) or github.path_of(repo) != name:
            return None
        about = _short(item["description"] or "")
        return {"repo": repo, "address": github.address(repo), "name": name, "about": about,
                "stars": _count(item["stars_count"]), "updated_utc": _utc(item["updated_at"]),
                # A project whose page of releases is switched off offers none, whatever it had before.
                "releases": 0 if item.get("has_releases") is False else _count(item["release_counter"]),
                "fork": item["fork"] is True, "copy": item["mirror"] is True or bool(COPY.match(about)),
                "archived": item["archived"] is True}

    # ---- the files of a commit, for a source build
    def tree(self, repo, commit, cancel=None):
        """Everything in a commit. The API gives it in pages."""
        path, found = github.path_of(repo), []
        for page in range(1, MAX_TREE_PAGES + 1):
            fetch.check_cancel(cancel)
            data = self.get_json("/repos/%s/git/trees/%s?recursive=true&per_page=%d&page=%d"
                                 % (path, commit, TREE_PAGE, page), path)
            entries = data.get("tree") if isinstance(data, dict) else None
            if entries and not (isinstance(entries, list) and all(
                    isinstance(entry, dict) and isinstance(entry.get("path"), str) for entry in entries)):
                raise self._unreadable()
            found += entries or []
            if not entries or not data.get("truncated"):
                return found
        raise github.ApiError("%s has more files than rbench reads" % path)

    def file_at(self, repo, commit, path, max_bytes, cancel=None):
        """The bytes of a file in a commit, by the API."""
        fetch.check_cancel(cancel)
        data = self.get_json("/repos/%s/contents/%s?ref=%s"
                             % (github.path_of(repo), urllib.parse.quote(path), commit), path)
        try:
            body = base64.b64decode(data["content"])
        except (KeyError, TypeError, ValueError):
            raise github.ApiError("%s did not send %s" % (self.name, path)) from None
        if len(body) > max_bytes:
            raise github.ApiError("%s is larger than %d bytes" % (path, max_bytes))
        return body

    # ---- the files of a release
    def file_hosts(self, release, asset, cancel=None):
        """The hosts that a download of this file and of the release's checksum files would use, the site first. Only
        the site is asked: where it sends rbench on to another host, that host's name is all that is taken."""
        self._refuse_large(asset)
        hosts = [self.name]
        for item in [asset] + [other for other, _bare in github.checksum_assets(release, asset)]:
            url = item.get("url")
            for _hop in range(fetch.MAX_REDIRECTS):
                fetch.check_cancel(cancel)
                host = github.public_url_host(url)
                if host is None:
                    raise self._bad_address(item, url)
                if host not in hosts:
                    hosts.append(host)
                if host != self.name:
                    break
                try:
                    response = self._in_time(lambda stop, at=url: fetch.request(
                        at, (self.name,), follow=False, timeout=self.timeout, cancel=stop), cancel)
                    response.close()                                    # nothing of a file is read
                    location = response.header("location")
                    if response.status in fetch.REDIRECTS and location:
                        url = fetch.join(url, location)
                        continue
                except fetch.FetchError as error:
                    raise self._file_error(error, release, item) from None
                if response.status != 200:
                    raise self._file_error(fetch.HttpError(url, response.status), release, item)
                break
        return hosts

    def download_hosts(self, release, asset, agreed=None):
        """Exactly the hosts that the user agreed to; HostsNeeded asks when there are none, or when what a runner's
        record names is no list of public hosts."""
        if agreed and isinstance(agreed, (list, tuple)) and all(github.public_host(host) for host in agreed):
            return tuple(agreed)
        raise HostsNeeded(self.name, release, asset, self.file_hosts(release, asset))

    def _refuse_large(self, asset):
        if (asset.get("size") or 0) > MAX_FILE_BYTES:
            raise self._too_large(asset)

    @staticmethod
    def _too_large(asset):
        return github.ApiError("%s has more than %.1f GB, and rbench takes no larger file"
                               % (asset["name"], MAX_FILE_BYTES / 1e9))

    def _bad_address(self, item, url):
        return github.ApiError("%s gives an address for %s that rbench does not use (%s). It takes files only by https "
                               "from a host with a public name"
                               % (self.name, item["name"], fetch.strip_query(str(url))))

    def _file_error(self, error, release, item, asset=None):
        """The error of a file that did not come, in this module's words. asset: what is being downloaded, when the
        user has agreed to hosts for it and may be asked about one more."""
        name = item["name"]
        if isinstance(error, fetch.HostRefused):
            host = github.public_url_host(error.url)
            if host is None or asset is None:
                return self._bad_address(item, error.url)
            hosts = self.file_hosts(release, asset)
            if host not in hosts:           # further on in a chain: what was agreed to leads there and stays
                hosts = [self.name] + [name for name in error.allowed if name != self.name] + [host]
            return HostsNeeded(self.name, release, asset, hosts)
        if isinstance(error, fetch.HttpError):
            at = urllib.parse.urlsplit(error.at).hostname or self.name
            if error.status == 429:
                return github.ApiError("%s gives no more downloads for now (429): it was asked too often, or the "
                                       "project's downloads there are used up for this month. Try again later" % at,
                                       429)
            if error.status in (401, 403):
                return github.ApiError("%s does not let rbench download %s (%d)" % (at, name, error.status),
                                       error.status)
            if error.status in (404, 410):
                return github.ApiError("%s does not have %s any more (%d)" % (at, name, error.status), error.status)
            return github.ApiError("%s answered %d instead of sending %s; try again later" % (at, error.status, name),
                                   error.status)
        if isinstance(error, fetch.SizeMismatch):
            if not error.page and not item.get("size"):
                return self._too_large(item)
            return github.ApiError("a web page came instead of %s, so nothing was added; try again later" % name
                                   if error.page else "%s has %s bytes, and %s says it has %s: it was not used"
                                   % (name, error.got, self.name, error.expected))
        if isinstance(error, fetch.NetworkError):
            return github.Unreachable(str(error))
        return github.ApiError(str(error))

    def _read_checksums(self, release, asset, other, hosts, cancel):
        read = super()._read_checksums
        try:
            return self._in_time(lambda stop: read(release, asset, other, hosts, stop), cancel)
        except fetch.FetchError as error:
            raise self._file_error(error, release, other, asset) from None

    def expected_sha256(self, release, asset, cancel=None, hosts=None):
        found = super().expected_sha256(release, asset, cancel, hosts)
        files = [other["name"] for other, _bare in github.checksum_assets(release, asset)]
        if files and not found["sha256"]:       # the page said that the file is checked against it
            raise github.ApiError("%s of %s gives no SHA-256 for %s, so the file could not be checked and was not "
                                  "downloaded. %s" % (in_words(files), release["tag"], asset["name"], WAY_OUT))
        return found

    def unchecked(self, asset):
        """What is said before such a download and at its end."""
        return "the release on %s gives no SHA-256 for %s%s" % (self.name, asset["name"], (
            ": rbench can check only its size" if asset.get("size") else " and no size: rbench cannot check the file"))

    def download(self, release, asset, folder, sha256, hosts, progress=None, cancel=None):
        self._refuse_large(asset)
        try:
            info = fetch.download(asset["url"], folder, expected_size=asset.get("size"), expected_sha256=sha256,
                                  allowed_hosts=hosts, progress=progress, cancel=cancel, max_bytes=MAX_FILE_BYTES,
                                  passing=tuple(status for status in fetch.PASSING if status != 429))
        except fetch.FetchError as error:
            raise self._file_error(error, release, asset, asset) from None
        if not zipfile.is_zipfile(info["path"]):
            fetch.remove_quietly(info["path"])
            raise github.ApiError("what came as %s is not a zip file, so nothing was added; try again later"
                                  % asset["name"])
        return info
