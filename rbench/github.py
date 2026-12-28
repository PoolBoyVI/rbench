# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""GitHub: what a pasted address means, a repository's releases, the asset to download, and its expected hash.

Only public, read-only requests and no token: GET /repos/<o>/<r> and GET /repos/<o>/<r>/releases (ETag-cached
under <data root>\\cache\\github, answers younger than GitHub's max-age reused without a request), the web
redirect of /releases/latest (no API request), and the git refs advertisement (no API request, no git needed).
GitHub allows 60 API requests per hour per network without a token; when they are used up, RateLimited says until
when. Every request is limited to GitHub's own hosts (fetch's allowlist).

Typed errors, each with a plain sentence as str(): NotFound (missing or private), Blocked (for example a DMCA
takedown: reason, date and notice link), RateLimited (reset time), Unreachable (no network), ApiError (anything
else), BadRepo (an address that is not a GitHub repository).

    parse_repo("https://github.com/o/r/releases/tag/v1")   -> "o/r"
    releases("o/r")                                        -> [{tag, published_utc, prerelease, assets: [...]}, ...]
    pick_asset(release)                                    -> the Windows zip, a list when the user must choose,
                                                              or None (no_asset_reason() says why)
    expected_sha256(release, asset)                        -> {sha256, checked_by, problems}

Standard library only.
"""

import hashlib
import json
import os
import re
import time
import urllib.parse
from datetime import datetime, timezone

from . import __version__, fetch, paths

API = "https://api.github.com"
WEB = "https://github.com"
API_VERSION = "2022-11-28"
# Hosts a runner release download may use (design 4.1): the API, the web site, and GitHub's download hosts.
RELEASE_HOSTS = ("api.github.com", "github.com", "release-assets.githubusercontent.com",
                 "objects.githubusercontent.com", "codeload.github.com")
FRESH_S = 60
PER_PAGE = 30
MAX_JSON_BYTES = 16 << 20
MAX_REFS_BYTES = 32 << 20
MAX_CHECKSUM_BYTES = 256 << 10
MAX_BODY_CHARS = 20000

_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_NAME = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")


# ---------------------------------------------------------------- errors

class BadRepo(ValueError):
    """Text that is not a GitHub repository address."""


class GitHubError(Exception):
    """A GitHub request that failed. str() is a plain sentence for the user."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class NotFound(GitHubError):
    pass


class Blocked(GitHubError):
    def __init__(self, what, reason=None, created_at=None, notice_url=None, status=451):
        since = (" since %s" % _readable_utc(created_at)) if created_at else ""
        cause = "a DMCA takedown notice" if (reason or "").lower() == "dmca" else (reason or "an unstated reason")
        message = "GitHub blocks access to %s because of %s%s" % (what, cause, since)
        if notice_url:
            message += "; notice: %s" % notice_url
        super().__init__(message, status)
        self.reason = reason
        self.created_at = created_at
        self.notice_url = notice_url


class RateLimited(GitHubError):
    def __init__(self, reset_epoch=None, limit=None, status=403):
        self.reset_epoch = int(reset_epoch) if reset_epoch is not None else None
        self.reset_utc = (datetime.fromtimestamp(self.reset_epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                          if self.reset_epoch is not None else None)
        self.limit = limit
        per = ("limit of %s requests per hour" % limit) if limit else "request limit"
        if self.reset_utc:
            message = ("GitHub's %s for this network is used up until %s UTC; try again then"
                       % (per, self.reset_utc[11:16]))
        else:
            message = "GitHub's %s for this network is used up for now; try again later" % per
        super().__init__(message, status)


class Unreachable(GitHubError):
    pass


class ApiError(GitHubError):
    pass


def _readable_utc(text):
    try:
        moment = datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return str(text)
    return moment.strftime("%Y-%m-%d %H:%M UTC")


# ---------------------------------------------------------------- addresses

def parse_url(text):
    """{repo: "o/r", tag, ref} from what a user pastes: https://github.com/o/r (also with .git, /releases,
    /releases/tag/<tag>, /tree/<ref>, /commit/<sha>, a query or a fragment), github.com/o/r, the SSH clone
    addresses (the "git" user at github.com, in scp form with ":o/r.git" or as ssh://) or plain o/r. Other hosts
    (mirrors included) raise BadRepo."""
    raw = str(text or "").strip()
    if not raw:
        raise BadRepo("paste a GitHub address such as https://github.com/owner/name")
    scp = re.match(r"^git@github\.com:(.+)$", raw, re.IGNORECASE)
    with_host = True
    if scp:
        path = scp.group(1)
    elif re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", raw):
        try:
            parts = urllib.parse.urlsplit(raw)
            host = (parts.hostname or "").lower()
        except ValueError:
            raise BadRepo("this address cannot be read: %s" % raw) from None
        if parts.scheme.lower() not in ("http", "https", "ssh", "git") or host not in ("github.com", "www.github.com"):
            raise BadRepo("only github.com repositories can be added (this address is on %s)" % (host or "no host"))
        path = parts.path
    elif re.match(r"^(?:www\.)?github\.com/", raw, re.IGNORECASE):
        path = raw.split("/", 1)[1]
    else:
        path = raw
        with_host = False
    path = re.split(r"[?#]", path, 1)[0]
    segments = [segment for segment in path.split("/") if segment]
    if len(segments) < 2 or (not with_host and len(segments) != 2):
        raise BadRepo("not a GitHub repository address (expected owner/name): %s" % raw)
    owner, name = segments[0], segments[1]
    if name.lower().endswith(".git"):
        name = name[:-4]
    if not _OWNER.match(owner) or not _NAME.match(name) or name in (".", ".."):
        raise BadRepo("not a GitHub repository name: %s/%s" % (owner, name))
    rest = [urllib.parse.unquote(segment) for segment in segments[2:]]
    tag = ref = None
    if len(rest) >= 3 and rest[0] == "releases" and rest[1] == "tag":
        tag = "/".join(rest[2:])
    elif len(rest) >= 2 and rest[0] in ("tree", "commit", "commits"):
        ref = "/".join(rest[1:])
    return {"repo": "%s/%s" % (owner, name), "tag": tag, "ref": ref}


def parse_repo(text):
    """"owner/name" of a pasted GitHub address (see parse_url); BadRepo otherwise."""
    return parse_url(text)["repo"]


# ---------------------------------------------------------------- records

def _sha256_of_digest(digest):
    try:
        return fetch.normalize_sha256(digest) if str(digest or "").lower().startswith("sha256:") else None
    except ValueError:
        return None


def asset_record(asset):
    return {"id": asset.get("id"), "name": str(asset.get("name") or ""), "size": asset.get("size"),
            "digest": asset.get("digest"), "sha256": _sha256_of_digest(asset.get("digest")),
            "content_type": asset.get("content_type"), "state": asset.get("state"),
            "url": asset.get("browser_download_url") or asset.get("url"),
            "updated_utc": asset.get("updated_at")}


def release_record(release):
    return {"id": release.get("id"), "tag": str(release.get("tag_name") or ""), "name": release.get("name") or "",
            "published_utc": release.get("published_at"), "created_utc": release.get("created_at"),
            "prerelease": bool(release.get("prerelease")), "draft": bool(release.get("draft")),
            "target_commitish": release.get("target_commitish"), "html_url": release.get("html_url"),
            "body": str(release.get("body") or "")[:MAX_BODY_CHARS],
            "assets": [asset_record(asset) for asset in release.get("assets") or []]}


def repo_record(data):
    licence = data.get("license") or {}
    owner = data.get("owner") or {}
    return {"repo": data.get("full_name"), "owner": owner.get("login"), "name": data.get("name"),
            "description": data.get("description") or "", "html_url": data.get("html_url"),
            "default_branch": data.get("default_branch"),
            "license": licence.get("spdx_id"), "license_name": licence.get("name"),
            "archived": bool(data.get("archived")), "disabled": bool(data.get("disabled")),
            "private": bool(data.get("private")), "fork": bool(data.get("fork")),
            "created_utc": data.get("created_at"), "pushed_utc": data.get("pushed_at"),
            "stars": data.get("stargazers_count")}


# ---------------------------------------------------------------- choosing the asset

# Never a runner build: installers, other systems and architectures, sources, symbols, checksums, licence or
# documentation archives, other formats.
_EXCLUDE = re.compile(r"(?i)(setup|installer|vc_redist|linux|macos|darwin|osx|[-_]mac\b|arm64|aarch64|android|"
                      r"[-_.]ios\b|source|[-_]src\b|symbols|\.pdb|debug|dsym|sha256|sha512|sums|checksum|"
                      r"licen[cs]es?\b|notices?\b|[-_]docs?\b|fuentes|quellen|[-_]sources?\b)")
# A part of a runner, not the whole of it: offered only when a release has nothing that looks whole.
_PART = re.compile(r"(?i)(^|[-_. ])(engine|runtime|core|libs?|plugins?|addons?|patch|shaders?|assets?|data|lang|"
                   r"drop-?in|delta|upgrade|from)"
                   r"([-_. ]|\.zip$)")
_PREFER = (("win64", 3), ("windows", 3), ("win", 1), ("x64", 2), ("x86_64", 2), ("amd64", 2))
_INSTALLER = re.compile(r"(?i)(setup|installer)|\.(msi|msix|appx)$")


def _usable(asset):
    name = asset.get("name") or ""
    lower = name.lower()
    state = asset.get("state")
    return lower.endswith(".zip") and not _EXCLUDE.search(lower) and state in (None, "uploaded")


def _score(name, repo_name):
    lower = name.lower()
    score = sum(points for token, points in _PREFER if token in lower)
    if repo_name and lower.startswith(repo_name.lower()):
        score += 1
    if _PART.search(lower):
        score -= 5
    return score


def asset_pattern(asset_name, tag):
    """A pattern that finds "the same" asset in a later release: the tag (and the tag without its leading v)
    in the name become a wildcard, e.g. runner-v2.9-windows-x64.zip -> runner-(.+)-windows-x64\\.zip."""
    escaped = re.escape(asset_name)
    for version in sorted({tag, tag[1:] if tag[:1] in "vV" else tag} - {""}, key=len, reverse=True):
        token = re.escape(version)
        if token in escaped:
            return escaped.replace(token, "(.+)")
    return escaped


def pick_asset(release, pattern=None, repo_name=None):
    """The asset of a release to download: a Windows .zip, never an installer, another system's build, sources,
    symbols or a checksum file. With pattern (asset_pattern of an earlier choice) the one asset matching it wins.
    Returns the asset, a list of equally good assets (the user picks), or None (see no_asset_reason)."""
    assets = [asset for asset in release.get("assets") or [] if _usable(asset)]
    if pattern:
        matching = [asset for asset in assets if re.fullmatch(pattern, asset.get("name") or "")]
        if len(matching) == 1:
            return matching[0]
    if not assets:
        return None
    if repo_name is None:
        repo_name = ""
    scored = sorted(((_score(asset["name"], repo_name), asset) for asset in assets), key=lambda item: -item[0])
    best = [asset for score, asset in scored if score == scored[0][0]]
    return best[0] if len(best) == 1 else best


def no_asset_reason(release):
    """Why pick_asset found nothing, in plain words (None when it found something)."""
    if pick_asset(release) is not None:
        return None
    names = [asset.get("name") or "" for asset in release.get("assets") or []]
    installers = [name for name in names if _INSTALLER.search(name)]
    if installers:
        return ("this release offers only an installer (%s); rbench never runs installers: install it yourself and "
                "use Pick program, or build from source" % ", ".join(installers))
    if not names:
        return "this release has no files to download; try another release or build from source"
    if any(name.lower().endswith(".exe") for name in names):
        return ("this release has no Windows .zip (it offers %s); download it yourself and use Pick program, or "
                "build from source" % ", ".join(names))
    return ("this release has no Windows .zip (it offers %s); try another release or build from source"
            % ", ".join(names))


# ---------------------------------------------------------------- checksums

_GNU = re.compile(r"^([0-9A-Fa-f]{64})\s+\*?(.+?)\s*$")
_BSD = re.compile(r"^SHA256\s*\((.+)\)\s*=\s*([0-9A-Fa-f]{64})\s*$", re.IGNORECASE)
_BARE = re.compile(r"^([0-9A-Fa-f]{64})\s*$")


def parse_checksums(text, file_name, bare_ok=False):
    """The SHA-256 a checksum file gives for file_name: "<hex>  <name>" (GNU, also "*<name>"), "SHA256 (<name>) =
    <hex>" (BSD), or, when bare_ok (a "<asset>.sha256" file), a lone hex value. None when the file names no hash
    for it; ValueError when it names two different ones."""
    found = set()
    wanted = file_name.casefold()
    lines = [line.strip() for line in str(text).lstrip("﻿").splitlines() if line.strip()]
    for line in lines:
        match = _GNU.match(line)
        if match:
            name, value = match.group(2), match.group(1)
        else:
            match = _BSD.match(line)
            if not match:
                continue
            name, value = match.group(1), match.group(2)
        if name.replace("\\", "/").rsplit("/", 1)[-1].casefold() == wanted:
            found.add(value.lower())
    if not found and bare_ok:
        bare = [line for line in lines if _BARE.match(line)]
        if len(bare) == 1 and len(lines) == 1:
            found.add(bare[0].lower())
    if len(found) > 1:
        raise ValueError("the checksum file names two different hashes for %s" % file_name)
    return found.pop() if found else None


def checksum_assets(release, asset):
    """The release's checksum files that can name this asset's hash: [(asset, bare_ok)]."""
    name = (asset.get("name") or "").casefold()
    found = []
    for other in release.get("assets") or []:
        other_name = (other.get("name") or "").casefold()
        if other_name in ("sha256sums.txt", "sha256sums", "checksums.txt", "sha256sum.txt"):
            found.append((other, False))
        elif other_name in (name + ".sha256", name + ".sha256sum", name + ".sha256.txt"):
            found.append((other, True))
    return found


def checksum_sources(release, asset):
    """What the asset can be checked against, without a request: ["github-digest", "SHA256SUMS.txt", ...]."""
    sources = ["github-digest"] if _sha256_of_digest(asset.get("digest")) else []
    return sources + [other.get("name") for other, _ in checksum_assets(release, asset)]


class ChecksumConflict(GitHubError):
    pass


# ---------------------------------------------------------------- the client

def _host_of(base):
    parts = urllib.parse.urlsplit(base)
    host = (parts.hostname or "").lower()
    default = 443 if parts.scheme == "https" else 80
    return host if (parts.port or default) == default else "%s:%d" % (host, parts.port)


def _default_cache_dir():
    """<data root>\\cache\\github (design 2.5); the data root is paths.data_root() (design 7.3.1)."""
    return os.path.join(paths.data_root(), "cache", "github")


def _max_age(headers):
    match = re.search(r"max-age=(\d+)", headers.get("cache-control", "") or "")
    return min(int(match.group(1)), 3600) if match else FRESH_S


class Client:
    """GitHub access with its own bases (tests and the development server point it at a local server), cache
    folder and time-out. Module-level functions use the default client (configure() replaces it)."""

    def __init__(self, api=API, web=WEB, cache_dir="default", timeout=fetch.TIMEOUT_S):
        self.api = api.rstrip("/")
        self.web = web.rstrip("/")
        self.cache_dir = _default_cache_dir() if cache_dir == "default" else cache_dir
        self.timeout = timeout

    # ---- hosts
    def api_hosts(self):
        return (_host_of(self.api),)

    def web_hosts(self):
        return (_host_of(self.web),)

    def release_hosts(self):
        """The hosts a release download may use: design 4.1's list, plus this client's own bases."""
        return tuple(sorted(set(RELEASE_HOSTS) | set(self.api_hosts()) | set(self.web_hosts())))

    # ---- cache
    def _cache_path(self, url):
        if not self.cache_dir:
            return None
        return os.path.join(self.cache_dir, hashlib.sha256(url.encode("utf-8")).hexdigest()[:32] + ".json")

    def _cache_read(self, url):
        path = self._cache_path(url)
        if not path or not os.path.isfile(path):
            return None
        try:
            with open(path, encoding="utf-8") as handle:
                entry = json.load(handle)
        except (OSError, ValueError):
            return None
        return entry if isinstance(entry, dict) and entry.get("url") == url and "data" in entry else None

    def _cache_write(self, url, entry):
        path = self._cache_path(url)
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            temporary = path + ".%d.tmp" % os.getpid()
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(entry, handle)
            os.replace(temporary, path)
        except OSError:
            pass

    # ---- requests
    def get_json(self, path, what):
        """The JSON answer of GET <api><path>, from the cache when it is fresh or GitHub says 304."""
        url = self.api + path
        entry = self._cache_read(url)
        now = time.time()
        if entry and now - entry.get("fetched", 0) < entry.get("max_age", 0):
            return entry["data"]
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
        if entry and entry.get("etag"):
            headers["If-None-Match"] = entry["etag"]
        try:
            response = fetch.request(url, self.api_hosts(), headers=headers, timeout=self.timeout)
        except fetch.HostRefused as error:
            raise ApiError("GitHub's API pointed somewhere else (%s); nothing was read" % error) from None
        except fetch.NetworkError as error:
            raise Unreachable("GitHub cannot be reached: %s" % error) from None
        except fetch.FetchError as error:
            raise ApiError(str(error)) from None
        try:
            status = response.status
            if status == 304 and entry:
                entry["fetched"] = now
                entry["max_age"] = _max_age(response.headers)
                self._cache_write(url, entry)
                return entry["data"]
            body = _whole_answer(response, MAX_JSON_BYTES)
        finally:
            response.close()
        if status == 200:
            try:
                data = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise ApiError("GitHub sent an answer that is not JSON for %s" % what, status) from None
            self._cache_write(url, {"url": url, "etag": response.header("etag"), "fetched": now,
                                    "max_age": _max_age(response.headers), "data": data})
            return data
        raise answer_error(status, response.headers, body, what)

    def repo_info(self, repo):
        repo = parse_repo(repo)
        data = self.get_json("/repos/%s" % repo, repo)
        if not isinstance(data, dict) or not data.get("full_name"):
            raise ApiError("GitHub's answer for %s has no repository in it" % repo)
        return repo_record(data)

    def releases(self, repo, include_pre=False):
        repo = parse_repo(repo)
        data = self.get_json("/repos/%s/releases?per_page=%d" % (repo, PER_PAGE), repo)
        if not isinstance(data, list):
            raise ApiError("GitHub's answer for the releases of %s is not a list" % repo)
        found = [release_record(item) for item in data if isinstance(item, dict) and not item.get("draft")]
        if not include_pre:
            found = [release for release in found if not release["prerelease"]]
        found.sort(key=lambda release: release["published_utc"] or release["created_utc"] or "", reverse=True)
        return found

    def release(self, repo, tag):
        """One release by its tag, for one that is not among the newest PER_PAGE."""
        repo = parse_repo(repo)
        data = self.get_json("/repos/%s/releases/tags/%s" % (repo, urllib.parse.quote(tag, safe="")), repo)
        if not isinstance(data, dict):
            raise ApiError("GitHub's answer for release %s of %s has no release in it" % (tag, repo))
        return release_record(data)

    def latest_tag(self, repo):
        """The newest stable release's tag from the web redirect of /releases/latest (costs no API request);
        None when the repository has no release."""
        repo = parse_repo(repo)
        url = "%s/%s/releases/latest" % (self.web, repo)
        for _hop in range(4):
            try:
                response = fetch.request(url, self.web_hosts(), follow=False, timeout=self.timeout,
                                         headers={"Accept": "text/html"})
            except fetch.NetworkError as error:
                raise Unreachable("GitHub cannot be reached: %s" % error) from None
            except fetch.FetchError as error:
                raise ApiError(str(error)) from None
            try:
                status, location = response.status, response.header("location")
                body = _whole_answer(response, 1 << 16) if status not in fetch.REDIRECTS and status != 200 else b""
            finally:
                response.close()
            if status in fetch.REDIRECTS and location:
                target = urllib.parse.urljoin(url, location)
                try:
                    fetch.check_url(target, self.web_hosts())
                except fetch.HostRefused as error:
                    raise ApiError("GitHub pointed the latest release of %s somewhere else (%s)" % (repo, error)) from None
                path = urllib.parse.unquote(urllib.parse.urlsplit(target).path)
                match = re.match(r"^/[^/]+/[^/]+/releases/tag/(.+)$", path)
                if match:
                    return match.group(1)
                if path.rstrip("/").endswith("/releases/latest"):
                    url = target                    # the repository was renamed or moved: ask the new address
                    continue
                return None                         # GitHub sends a repository without releases to /releases
            if status == 200:
                return None
            raise answer_error(status, response.headers, body, repo)
        raise ApiError("GitHub kept redirecting the latest release of %s" % repo)

    def ls_remote(self, repo):
        """Branches and tags of a repository from the git refs advertisement (no API request, no git needed):
        {repo, head, default_branch, branches: {name: sha}, tags: {name: commit sha (annotated tags peeled)}}."""
        repo = parse_repo(repo)
        url = "%s/%s.git/info/refs?service=git-upload-pack" % (self.web, repo)
        # GitHub answers the smart protocol to agents that start with "git/".
        headers = {"User-Agent": "git/rbench-%s" % __version__}
        try:
            response = fetch.request(url, self.web_hosts(), headers=headers, timeout=self.timeout)
        except fetch.NetworkError as error:
            raise Unreachable("GitHub cannot be reached: %s" % error) from None
        except fetch.FetchError as error:
            raise ApiError(str(error)) from None
        try:
            status = response.status
            kind = response.header("content-type", "")
            body = _whole_answer(response, MAX_REFS_BYTES)
        finally:
            response.close()
        if status in (401, 404):
            raise NotFound("%s was not found on GitHub, or it is private" % repo, status)
        if status != 200:
            raise answer_error(status, response.headers, body, repo)
        if "x-git-upload-pack-advertisement" not in kind:
            raise ApiError("GitHub did not send the list of branches and tags of %s" % repo, status)
        refs = parse_refs_advertisement(body)
        refs["repo"] = repo
        return refs

    def expected_sha256(self, release, asset, cancel=None):
        """The SHA-256 a release asset must have, from GitHub's digest and the release's checksum files (read into
        memory from GitHub's download hosts): {sha256 (None when nothing names one), checked_by, problems}.
        ChecksumConflict when two sources disagree: then the asset must not be used."""
        expected = _sha256_of_digest(asset.get("digest"))
        checked_by = ["github-digest"] if expected else []
        problems = []
        for other, bare_ok in checksum_assets(release, asset):
            url = other.get("url") or other.get("browser_download_url")
            label = other.get("name")
            try:
                text = fetch.get_bytes(url, self.release_hosts(), max_bytes=MAX_CHECKSUM_BYTES,
                                       timeout=self.timeout, cancel=cancel).decode("utf-8", "replace")
                value = parse_checksums(text, asset.get("name") or "", bare_ok=bare_ok)
            except fetch.FetchError as error:
                problems.append("%s could not be read: %s" % (label, error))
                continue
            except ValueError as error:
                raise ChecksumConflict("%s: %s" % (label, error)) from None
            if value is None:
                problems.append("%s does not list %s" % (label, asset.get("name")))
            elif expected and value != expected:
                raise ChecksumConflict("%s gives %s for %s, but %s says %s; the file is not used"
                                       % (label, value, asset.get("name"), " and ".join(checked_by), expected))
            else:
                expected = value
                checked_by.append(label)
        return {"sha256": expected, "checked_by": checked_by, "problems": problems}


def _whole_answer(response, max_bytes):
    """The body of an answer; Unreachable when it breaks off while it is read (or is longer than max_bytes)."""
    try:
        return fetch.read_capped(response, max_bytes)
    except fetch.FetchError as error:
        raise Unreachable("GitHub's answer could not be read: %s" % error) from None


def answer_error(status, headers, body, what):
    """The typed error for a GitHub answer that is not a success."""
    headers = {str(key).lower(): value for key, value in (headers or {}).items()}
    try:
        data = json.loads(body.decode("utf-8")) if body else None
    except (UnicodeDecodeError, ValueError):
        data = None
    message = str(data.get("message") or "") if isinstance(data, dict) else ""
    block = data.get("block") if isinstance(data, dict) else None
    if isinstance(block, dict) or status == 451 or message.lower() == "repository access blocked":
        block = block if isinstance(block, dict) else {}
        return Blocked(what, block.get("reason"), block.get("created_at"), block.get("html_url"), status)
    remaining = headers.get("x-ratelimit-remaining")
    if status in (403, 429) and (remaining == "0" or "rate limit" in message.lower() or headers.get("retry-after")):
        reset = headers.get("x-ratelimit-reset")
        if (not reset or not str(reset).isdigit()) and str(headers.get("retry-after", "")).isdigit():
            reset = int(time.time()) + int(headers["retry-after"])
        return RateLimited(int(reset) if reset and str(reset).isdigit() else None, headers.get("x-ratelimit-limit"),
                           status)
    if status == 404:
        return NotFound("%s was not found on GitHub, or it is private" % what, status)
    if status >= 500:
        return ApiError("GitHub answered %d for %s; try again later" % (status, what), status)
    return ApiError("GitHub answered %d for %s%s" % (status, what, (": " + message) if message else ""), status)


def parse_refs_advertisement(body):
    """The refs of a git smart-HTTP advertisement (pkt-lines): {head, default_branch, branches, tags}."""
    refs, capabilities = {}, ""
    position = 0
    while position + 4 <= len(body):
        try:
            length = int(body[position:position + 4], 16)
        except ValueError:
            raise ApiError("the list of branches and tags could not be read") from None
        if length == 0:
            position += 4
            continue
        if length < 4 or position + length > len(body):
            raise ApiError("the list of branches and tags is cut short")
        line = body[position + 4:position + length].decode("utf-8", "replace").rstrip("\n")
        position += length
        if line.startswith("#"):
            continue
        if "\0" in line:
            line, capabilities = line.split("\0", 1)
        sha, _, name = line.partition(" ")
        if _SHA.match(sha) and name and name != "capabilities^{}":
            refs[name] = sha
    default_branch = None
    match = re.search(r"symref=HEAD:refs/heads/(\S+)", capabilities)
    if match:
        default_branch = match.group(1)
    branches = {name[11:]: sha for name, sha in refs.items() if name.startswith("refs/heads/")}
    tags = {}
    for name, sha in refs.items():
        if name.startswith("refs/tags/") and not name.endswith("^{}"):
            tags[name[10:]] = refs.get(name + "^{}", sha)
    return {"head": refs.get("HEAD"), "default_branch": default_branch, "branches": branches, "tags": tags}


# ---------------------------------------------------------------- module-level API (design 7.3.5)

_default = None


def client():
    global _default
    if _default is None:
        _default = Client()
    return _default


def configure(new_client):
    """Replace the default client (tests, the development server); returns the previous one. None resets."""
    global _default
    previous = _default
    _default = new_client
    return previous


def repo_info(repo):
    return client().repo_info(repo)


def releases(repo, include_pre=False):
    return client().releases(repo, include_pre)


def release(repo, tag):
    return client().release(repo, tag)


def latest_tag(repo):
    return client().latest_tag(repo)


def ls_remote(repo):
    return client().ls_remote(repo)


def expected_sha256(release, asset, cancel=None):
    return client().expected_sha256(release, asset, cancel)


def release_hosts():
    return client().release_hosts()
