# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Test support for GitHub answers and downloads (WP-E1; other packages may import it, read only).

- load(name): a fixture of this folder, with every "{sha256:TEXT}" token in its strings replaced by
  constructed_sha256(TEXT). The fixtures hold no real digests: those values are constructed.
- ReplayTransport: a fetch transport that answers from a table of URLs (recorded or constructed chains), so the
  redirect and allowlist logic runs on real host names without a network.
- serve_runtime(): Microsoft's NuGet with one constructed package, a further Direct3D 12 runtime, and pins for it.
- FixtureServer: a local HTTP server on 127.0.0.1 that answers like GitHub's API, web site and download hosts;
  serve_releases() publishes releases with real files behind a redirect, like GitHub does.

Standard library only; nothing here touches the network beyond 127.0.0.1.
"""
import copy
import hashlib
import http.server
import io
import json
import os
import re
import sys
import threading
import urllib.parse
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from rbench import fetch, github, runtimes  # noqa: E402

TOKEN = re.compile(r"\{sha256:([^}]*)\}")


def constructed_sha256(text):
    return hashlib.sha256(("constructed " + text).encode("utf-8")).hexdigest()


def expand(value):
    if isinstance(value, str):
        return TOKEN.sub(lambda match: constructed_sha256(match.group(1)), value)
    if isinstance(value, list):
        return [expand(item) for item in value]
    if isinstance(value, dict):
        return {key: expand(item) for key, item in value.items()}
    return value


def load(name):
    with open(os.path.join(HERE, name + ".json"), encoding="utf-8") as handle:
        return expand(json.load(handle))


def releases(label):
    """The constructed API answer (a list) of GET /repos/example-owner/<label>/releases."""
    return load("releases-" + label)


def special(label):
    """One constructed release of releases-constructed.json (installer-only, ambiguous, ...)."""
    return load("releases-constructed")[label]


def answer(name):
    return load("answers")[name]


def chain(name):
    return load("chains")[name]


# ---------------------------------------------------------------- replay transport

class ReplayTransport:
    """fetch transport answering from {url: (status, headers, body)}; any other URL answers 404. .asked lists
    (method, url, headers) of every request. A body may be bytes or a file-like object."""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.asked = []

    def add(self, url, status=200, headers=None, body=b""):
        self.routes[url] = (status, dict(headers or {}), body)

    def add_chain(self, recorded, body, length=True):
        """The hops of a chain fixture: every hop but the last redirects to its location; the last answers 200
        with body."""
        hops = recorded["hops"]
        for hop in hops[:-1]:
            self.add(hop["url"], hop["status"], {"Location": hop["location"]})
        headers = {"Content-Length": str(len(body))} if length else {}
        self.add(hops[-1]["url"], hops[-1].get("status", 200), headers, body)

    def open(self, url, headers, timeout, method="GET"):
        self.asked.append((method, url, dict(headers)))
        status, answer_headers, body = self.routes.get(url, (404, {}, b"not found"))
        stream = body if hasattr(body, "read") else io.BytesIO(body)
        return fetch.Response(status, answer_headers, url, stream)


class NuGet(ReplayTransport):
    """Answers for api.nuget.org from its table; every other address goes to the transport that was there before."""

    def __init__(self):
        super().__init__()
        self.before = fetch.set_transport(self)

    def open(self, url, headers, timeout, method="GET"):
        if urllib.parse.urlsplit(url).hostname != "api.nuget.org":
            return self.before.open(url, headers, timeout, method)
        return super().open(url, headers, timeout, method)


def serve_runtime(test, folder, core, sdk=621):
    """While the test runs NuGet has a constructed package of the further Direct3D 12 runtime `sdk`, with core as its
    D3D12Core.dll, and rbench's pins (written into folder) are for its files, which nobody signed. Returns (the
    transport, {file name: bytes})."""
    with open(runtimes.PINS_FILE, encoding="utf-8") as handle:
        pins = json.load(handle)
    item, files, package = pins["further"]["d3d12-%d" % sdk], {}, io.BytesIO()
    with zipfile.ZipFile(package, "w") as archive:
        for entry in item["files"]:
            data = core if entry["name"] == "D3D12Core.dll" else b"constructed " + entry["name"].encode()
            files[entry["name"]] = data
            archive.writestr(entry["path"], data)
            entry["sha256"] = hashlib.sha256(data).hexdigest()
    package = package.getvalue()
    item.update(archive_sha256=hashlib.sha256(package).hexdigest(), archive_bytes=len(package), signer=None)
    pins["items"]["d3d12"]["signer"] = None
    path = os.path.join(folder, "constructed-pins.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(pins, handle)
    patcher = mock.patch.object(runtimes, "PINS_FILE", path)
    patcher.start()
    test.addCleanup(patcher.stop)
    nuget = NuGet()
    test.addCleanup(fetch.set_transport, nuget.before)
    nuget.add(item["url"], 200, {"Content-Length": str(len(package))}, package)
    return nuget, files


# ---------------------------------------------------------------- local server

class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _answer(self, head_only=False):
        server = self.server
        server.requests.append((self.command, self.path, dict(self.headers.items())))
        route = server.routes.get(self.path) or server.routes.get(self.path.split("?", 1)[0])
        if route is None:
            route = {"status": 404, "headers": {"Content-Type": "application/json"},
                     "body": b'{"message":"Not Found","status":"404"}', "etag": None}
        etag = route.get("etag")
        if etag and self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = route["body"]
        self.send_response(route["status"])
        for key, value in route["headers"].items():
            self.send_header(key, value)
        if etag:
            self.send_header("ETag", etag)
        if callable(body):
            if "Content-Length" not in route["headers"]:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if not head_only:
                try:
                    body(self.wfile)
                except (ConnectionError, OSError):
                    pass
            return
        if "Content-Length" not in route["headers"]:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head_only:
            try:
                self.wfile.write(body)
            except (ConnectionError, OSError):
                pass

    def do_GET(self):
        self._answer()

    def do_HEAD(self):
        self._answer(head_only=True)


class FixtureServer:
    """A local HTTP server: add(path, status, headers, body) with body bytes, a dict or list (sent as JSON), or a
    callable(wfile) that writes the body itself. Use as a context manager. .base is http://127.0.0.1:<port>;
    .host is "127.0.0.1:<port>" (what an allowlist names)."""

    def __init__(self):
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.routes = {}
        self.httpd.requests = []
        self.port = self.httpd.server_address[1]
        self.host = "127.0.0.1:%d" % self.port
        self.base = "http://%s" % self.host
        self._thread = None

    @property
    def requests(self):
        return self.httpd.requests

    def add(self, path, status=200, headers=None, body=b"", etag=None):
        headers = dict(headers or {})
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
            headers.setdefault("Content-Type", "application/json; charset=utf-8")
        self.httpd.routes[path] = {"status": status, "headers": headers, "body": body, "etag": etag}

    def start(self):
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._thread is not None:
            self._thread.join(5)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    def client(self, cache_dir=None):
        """A github.Client whose API, web site and downloads are this server."""
        return github.Client(api=self.base + "/api", web=self.base, cache_dir=cache_dir)


def localize(value, base):
    """The fixture with GitHub's addresses pointing at a local server (api.github.com -> <base>/api)."""
    if isinstance(value, str):
        return value.replace("https://api.github.com", base + "/api").replace("https://github.com", base)
    if isinstance(value, list):
        return [localize(item, base) for item in value]
    if isinstance(value, dict):
        return {key: localize(item, base) for key, item in value.items()}
    return value


def serve_releases(server, repo, answer_list, files, redirect=True):
    """Publish releases on a FixtureServer the way GitHub does: GET /api/repos/<repo>/releases?per_page=30
    answers answer_list (addresses localized, each served asset's digest set from its real bytes), and every
    name in files ({asset name: bytes}) is downloadable at its browser_download_url, through a 302 to a signed
    /release-assets/... address when redirect. Returns the localized list."""
    published = localize(copy.deepcopy(answer_list), server.base)
    counter = 0
    for release in published:
        for asset in release["assets"]:
            data = files.get(asset["name"])
            if data is None:
                continue
            asset["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
            asset["size"] = len(data)
            path = urllib.parse.urlsplit(asset["browser_download_url"]).path
            if redirect:
                counter += 1
                target = "/release-assets/%d?sig=constructed&se=2026" % counter
                server.add(path, 302, {"Location": server.base + target})
                server.add(target, 200, {"Content-Type": "application/octet-stream"}, data)
            else:
                server.add(path, 200, {"Content-Type": "application/octet-stream"}, data)
    server.add("/api/repos/%s/releases?per_page=%d" % (repo, github.PER_PAGE), 200, {}, published)
    return published
