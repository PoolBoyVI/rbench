# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""fetch: the host allowlist, verified downloads that leave no .part file behind, and the signer check.

Downloads run against a local server on 127.0.0.1 or replay constructed redirect chains (tests/fixtures/github);
nothing reaches the network."""
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "fixtures", "github"))

import hashlib  # noqa: E402
import http.server  # noqa: E402

import github_fixtures as fx  # noqa: E402
from rbench import fetch, github, runtimes  # noqa: E402


def files_in(folder):
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


class TempMixin:
    def temp(self):
        folder = tempfile.mkdtemp(prefix="rbench-fetch-")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, True))
        return folder


class CheckUrl(unittest.TestCase):
    def test_allowed_https_hosts_pass(self):
        fetch.check_url("https://github.com/o/r/releases/download/v1/a.zip", ["github.com"])
        fetch.check_url("https://GitHub.com:443/o/r", ["github.com"])
        fetch.check_url("https://api.nuget.org/v3-flatcontainer/x.nupkg", ("api.nuget.org", "github.com"))

    def test_other_hosts_are_refused(self):
        for url in ("https://evil.example.net/a.zip", "https://evil.github.com/a.zip",
                    "https://github.com.evil.example.net/a.zip", "https://raw.githubusercontent.com/a",
                    "https://github.com:8443/a"):
            with self.assertRaises(fetch.HostRefused, msg=url) as caught:
                fetch.check_url(url, ["github.com"])
            self.assertIn("refused", str(caught.exception))

    def test_only_https_except_listed_loopback(self):
        with self.assertRaises(fetch.HostRefused):
            fetch.check_url("http://github.com/a", ["github.com"])
        with self.assertRaises(fetch.HostRefused):
            fetch.check_url("ftp://github.com/a", ["github.com"])
        with self.assertRaises(fetch.HostRefused):
            fetch.check_url("http://127.0.0.1:8123/a", ["github.com"])
        fetch.check_url("http://127.0.0.1:8123/a", ["127.0.0.1:8123"])
        with self.assertRaises(fetch.HostRefused):
            fetch.check_url("http://127.0.0.1:8124/a", ["127.0.0.1:8123"])

    def test_user_names_and_empty_hosts_are_refused(self):
        name = "user" + "@"
        with self.assertRaises(fetch.HostRefused):
            fetch.check_url("https://%sgithub.com/a" % name, ["github.com"])
        with self.assertRaises(fetch.HostRefused):
            fetch.check_url("https:///a", ["github.com"])
        with self.assertRaises(fetch.HostRefused):
            fetch.check_url("/relative/a", ["github.com"])

    def test_allowlist_is_required_and_a_list(self):
        with self.assertRaises(ValueError):
            fetch.check_url("https://github.com/a", [])
        with self.assertRaises(TypeError):
            fetch.check_url("https://github.com/a", "github.com")
        with self.assertRaises(ValueError):
            fetch.download("https://github.com/a", tempfile.gettempdir(), allowed_hosts=())

    def test_normalize_sha256(self):
        value = "AB" * 32
        self.assertEqual(fetch.normalize_sha256(value), value.lower())
        self.assertEqual(fetch.normalize_sha256("sha256:" + value), value.lower())
        for bad in ("", "abc", "zz" * 32, None):
            with self.assertRaises(ValueError):
                fetch.normalize_sha256(bad)

    def test_strip_query(self):
        self.assertEqual(fetch.strip_query("https://h.example.com/p/a.zip?sig=x&se=1#f"), "https://h.example.com/p/a.zip")


class ServerDownloads(TempMixin, unittest.TestCase):
    def setUp(self):
        self.server = fx.FixtureServer().start()
        self.addCleanup(self.server.stop)
        self.data = os.urandom(300000)
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.server.add("/files/runner.zip", 200, {}, self.data)
        self.dest = self.temp()
        pauses = mock.patch.object(fetch, "RETRY_PAUSES_S", (0, 0))
        pauses.start()
        self.addCleanup(pauses.stop)

    def url(self, path):
        return self.server.base + path

    def test_download_verifies_and_names_the_file_by_hash(self):
        seen = []
        info = fetch.download(self.url("/files/runner.zip"), self.dest, expected_size=len(self.data),
                              expected_sha256=self.sha.upper(), allowed_hosts=[self.server.host],
                              progress=lambda **fields: seen.append(fields))
        self.assertEqual(info["sha256"], self.sha)
        self.assertEqual(info["bytes"], len(self.data))
        self.assertEqual(info["path"], os.path.join(self.dest, self.sha + ".zip"))
        with open(info["path"], "rb") as handle:
            self.assertEqual(handle.read(), self.data)
        self.assertEqual(files_in(self.dest), [self.sha + ".zip"])
        self.assertEqual(seen[-1], {"bytes": len(self.data), "total": len(self.data)})
        self.assertEqual(info["chain"], [{"status": 200, "url": self.url("/files/runner.zip")}])

    def test_download_with_a_chosen_name_and_no_expectations(self):
        info = fetch.download(self.url("/files/runner.zip"), self.dest, allowed_hosts=[self.server.host],
                              name="payload.bin")
        self.assertEqual(os.path.basename(info["path"]), "payload.bin")
        self.assertEqual(info["sha256"], self.sha)
        with self.assertRaises(ValueError):
            fetch.download(self.url("/files/runner.zip"), self.dest, allowed_hosts=[self.server.host],
                           name="..\\escape.bin")

    def test_redirect_within_the_list_is_followed(self):
        self.server.add("/o/r/releases/download/v1/runner.zip", 302, {"Location": "/files/runner.zip"})
        info = fetch.download(self.url("/o/r/releases/download/v1/runner.zip"), self.dest,
                              expected_sha256=self.sha, allowed_hosts=[self.server.host])
        self.assertEqual([hop["status"] for hop in info["chain"]], [302, 200])
        self.assertEqual(info["final_url"], self.url("/files/runner.zip"))

    def test_redirect_outside_the_list_is_refused_before_it_is_asked(self):
        other = "http://localhost:%d/files/runner.zip" % self.server.port
        self.server.add("/go", 302, {"Location": other})
        with self.assertRaises(fetch.HostRefused) as caught:
            fetch.download(self.url("/go"), self.dest, allowed_hosts=[self.server.host])
        self.assertIn("localhost", str(caught.exception))
        self.assertEqual([path for _m, path, _h in self.server.requests], ["/go"])
        self.assertEqual(files_in(self.dest), [])

    def test_size_mismatch_from_the_announced_length_leaves_nothing(self):
        with self.assertRaises(fetch.SizeMismatch):
            fetch.download(self.url("/files/runner.zip"), self.dest, expected_size=len(self.data) - 1,
                           allowed_hosts=[self.server.host])
        self.assertEqual(files_in(self.dest), [])

    def test_size_overrun_without_a_length_stops_while_streaming(self):
        def body(out):
            for _ in range(20):
                out.write(b"x" * 65536)
        self.server.add("/endless", 200, {}, body)
        with self.assertRaises(fetch.SizeMismatch):
            fetch.download(self.url("/endless"), self.dest, expected_size=100000, allowed_hosts=[self.server.host])
        self.assertEqual(files_in(self.dest), [])
        with self.assertRaises(fetch.SizeMismatch):
            fetch.download(self.url("/endless"), self.dest, max_bytes=200000, allowed_hosts=[self.server.host])
        self.assertEqual(files_in(self.dest), [])

    def test_hash_mismatch_deletes_the_file(self):
        with self.assertRaises(fetch.HashMismatch) as caught:
            fetch.download(self.url("/files/runner.zip"), self.dest, expected_sha256="0" * 64,
                           allowed_hosts=[self.server.host])
        self.assertIn("deleted", str(caught.exception))
        self.assertEqual(files_in(self.dest), [])

    def test_http_error_leaves_nothing(self):
        with self.assertRaises(fetch.HttpError) as caught:
            fetch.download(self.url("/missing.zip"), self.dest, allowed_hosts=[self.server.host])
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(files_in(self.dest), [])

    def test_broken_connection_leaves_nothing(self):
        def body(out):
            out.write(b"y" * 1000)
            out.flush()
        self.server.add("/short", 200, {"Content-Length": "50000"}, body)
        with self.assertRaises(fetch.NetworkError):
            fetch.download(self.url("/short"), self.dest, allowed_hosts=[self.server.host], timeout=5)
        self.assertEqual(files_in(self.dest), [])

    def test_a_redirect_to_an_address_that_cannot_be_read_is_refused(self):
        self.server.add("/odd", 302, {"Location": "https://[::1/x"})
        with self.assertRaises(fetch.HostRefused):
            fetch.download(self.url("/odd"), self.dest, allowed_hosts=[self.server.host])

    def test_too_many_redirects(self):
        self.server.add("/loop", 302, {"Location": "/loop"})
        with self.assertRaises(fetch.FetchError) as caught:
            fetch.download(self.url("/loop"), self.dest, allowed_hosts=[self.server.host])
        self.assertIn("redirected more than", str(caught.exception))
        self.assertEqual(files_in(self.dest), [])

    def test_cancel_before_start_and_while_streaming(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(fetch.Cancelled):
            fetch.download(self.url("/files/runner.zip"), self.dest, allowed_hosts=[self.server.host], cancel=stop)
        self.assertEqual(self.server.requests, [])

        release, seen = threading.Event(), []

        def slow(out):
            out.write(b"z")
            out.flush()
            release.wait(5)
            out.write(b"z" * 65535)
        self.server.add("/slow", 200, {"Content-Length": "65536"}, slow)
        cancel = threading.Event()

        def progress(**fields):
            seen.append(fields["bytes"])
            cancel.set()
            release.set()
        with self.assertRaises(fetch.Cancelled):
            fetch.download(self.url("/slow"), self.dest, allowed_hosts=[self.server.host], cancel=cancel,
                           progress=progress)
        self.assertEqual((seen, files_in(self.dest)), ([1], []), "what has come is read without waiting for more")

    def test_cancel_may_be_a_callable(self):
        with self.assertRaises(fetch.Cancelled):
            fetch.download(self.url("/files/runner.zip"), self.dest, allowed_hosts=[self.server.host],
                           cancel=lambda: True)
        self.assertEqual(files_in(self.dest), [])

    def test_get_bytes_and_its_cap(self):
        self.server.add("/sums.txt", 200, {}, b"abc\n")
        self.assertEqual(fetch.get_bytes(self.url("/sums.txt"), [self.server.host]), b"abc\n")
        with self.assertRaises(fetch.FetchError):
            fetch.get_bytes(self.url("/files/runner.zip"), [self.server.host], max_bytes=1000)
        with self.assertRaises(fetch.HttpError):
            fetch.get_bytes(self.url("/nothing"), [self.server.host])

    def test_closed_port_is_a_network_error(self):
        server = fx.FixtureServer()
        port = server.port
        server.httpd.server_close()
        with self.assertRaises(fetch.NetworkError):
            fetch.download("http://127.0.0.1:%d/x" % port, self.dest, allowed_hosts=["127.0.0.1:%d" % port], timeout=5)
        self.assertEqual(files_in(self.dest), [])


class _Breaking(http.server.BaseHTTPRequestHandler):
    """Sends the file of its server, or the rest of it to a Range request whose If-Range fits, and breaks off after as
    many bytes as the server's next `cuts` entry says (None: it sends all; a negative one: this status alone)."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        server = self.server
        server.asked.append((self.headers.get("Range"), self.headers.get("If-Range")))
        server.change(len(server.asked))
        cut = server.cuts.pop(0) if server.cuts else None
        self.close_connection = True
        if cut is not None and cut < 0:
            self.send_error(-cut)
            return
        data, start = server.data, 0
        if server.ranges and self.headers.get("Range") and (
                server.careless or self.headers.get("If-Range") in server.marks.values()):
            start = int(self.headers["Range"][len("bytes="):-1])
        self.send_response(206 if start else 200)
        if start:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(data) - 1, len(data)))
        for name, value in server.marks.items():
            self.send_header(name, value)
        if not server.endless or not start:
            self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        try:
            self.wfile.write(data[start:] if cut is None else data[start:start + cut])
            while server.endless and start:
                self.wfile.write(bytes(65536))
        except OSError:                             # the download has had enough
            pass


class BrokenDownloads(TempMixin, unittest.TestCase):
    """A download whose connection breaks off, from a local server."""

    def setUp(self):
        server = self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Breaking)
        server.daemon_threads = True
        server.data = os.urandom(300000)
        server.marks = {"ETag": '"one"', "Last-Modified": "Sat, 05 Dec 2026 10:00:00 GMT"}
        server.asked, server.cuts, server.change = [], [], lambda number: None
        server.ranges, server.careless, server.endless = True, False, False
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(5)))
        self.dest, self.lines = self.temp(), []
        self.pauses((0, 0, 0))

    def pauses(self, seconds):
        patched = mock.patch.object(fetch, "RETRY_PAUSES_S", seconds)
        patched.start()
        self.addCleanup(patched.stop)

    def download(self, **more):
        def progress(line=None, **_counts):
            if line:
                self.lines.append(line)
        host = "127.0.0.1:%d" % self.server.server_address[1]
        info = fetch.download("http://%s/runner.zip" % host, self.dest, allowed_hosts=[host],
                              **dict({"progress": progress, "timeout": 20}, **more))
        with open(info["path"], "rb") as handle:
            self.assertEqual(handle.read(), self.server.data)
        self.assertEqual(info["sha256"], hashlib.sha256(self.server.data).hexdigest())
        self.assertEqual(files_in(self.dest), [os.path.basename(info["path"])])
        os.remove(info["path"])

    def test_it_goes_on_where_it_stopped(self):
        self.server.cuts = [200000, 50000]
        self.download(expected_size=300000, expected_sha256=hashlib.sha256(self.server.data).hexdigest())
        self.assertEqual(self.server.asked, [(None, None), ("bytes=200000-", '"one"'), ("bytes=250000-", '"one"')])
        self.assertEqual(self.lines, [
            "the connection broke off at 0.2 MB of 0.3 MB; going on in 0 s (try 1 of 3)", "going on at 0.2 MB",
            "the connection broke off at 0.2 MB of 0.3 MB; going on in 0 s (try 2 of 3)", "going on at 0.2 MB"])

    def test_the_date_names_the_file_when_there_is_no_strong_etag(self):
        for etag in (None, 'W/"one"'):
            with self.subTest(etag=etag):
                self.server.asked, self.server.cuts = [], [200000]
                self.server.marks = {"Last-Modified": "Sat, 05 Dec 2026 10:00:00 GMT"}
                if etag:
                    self.server.marks["ETag"] = etag
                self.download()
                self.assertEqual(self.server.asked[1:], [("bytes=200000-", "Sat, 05 Dec 2026 10:00:00 GMT")])

    def test_it_starts_again_when_the_rest_is_not_offered_or_of_another_file(self):
        def another(size, etag='"two"'):            # the file is replaced between the two requests
            def change(number):
                if number == 2:
                    self.server.data, self.server.marks = os.urandom(size), {"ETag": etag}
            return change

        for what, change, asked in (
                ("no name for the file", {"marks": {}}, [None, None]),
                ("no ranges", {"ranges": False}, [None, "bytes=200000-"]),
                ("another file", {"change": another(300000)}, [None, "bytes=200000-"]),
                # A server that does not look at If-Range sends the rest of the other file: that is not taken.
                ("the rest of another file", {"change": another(300000), "careless": True},
                 [None, "bytes=200000-", None]),
                ("the rest of a longer file", {"change": another(310000, '"one"'), "careless": True},
                 [None, "bytes=200000-", None])):
            with self.subTest(what):
                before = {name: getattr(self.server, name) for name in list(change) + ["data", "marks"]}
                for name, value in change.items():
                    setattr(self.server, name, value)
                self.server.asked, self.server.cuts, self.lines = [], [200000], []
                self.download()
                self.assertEqual([wanted for wanted, _mark in self.server.asked], asked)
                self.assertTrue(self.lines[-1].startswith("starting again from the beginning"), self.lines)
                for name, value in before.items():
                    setattr(self.server, name, value)

    def test_a_weak_etag_that_changed_is_another_file(self):
        # The same length and the same second, from a server that does not look at If-Range.
        self.server.marks["ETag"], self.server.careless, self.server.cuts = 'W/"one"', True, [200000]

        def change(number):
            if number == 2:
                self.server.data, self.server.marks["ETag"] = os.urandom(300000), 'W/"two"'
        self.server.change = change
        self.download()
        self.assertEqual([wanted for wanted, _mark in self.server.asked], [None, "bytes=200000-", None])

    def test_a_break_before_the_first_byte_is_told_as_it_is(self):
        self.server.cuts = [0]
        self.download()
        self.assertEqual(self.lines[1:], ["starting again from the beginning"])

    def test_an_address_that_cannot_be_asked_for_is_told_without_its_query(self):
        host = "127.0.0.1:%d" % self.server.server_address[1]
        with self.assertRaises(fetch.NetworkError) as caught:
            fetch.request("http://%s/a b?sig=secret" % host, [host])
        self.assertEqual(str(caught.exception),
                         "could not reach 127.0.0.1: the server sent an address that cannot be asked for")
        self.assertEqual(self.server.asked, [])

    def test_a_reason_that_is_a_sentence_gets_one_full_stop(self):
        real, asked = fetch.request, []

        def request(url, *args, **more):
            asked.append(url)
            if len(asked) > 1:
                raise fetch.NetworkError("The clock is wrong. Set it first.", url)
            return real(url, *args, **more)
        self.server.cuts = [1000]
        with mock.patch.object(fetch, "request", request), self.assertRaises(fetch.NetworkError) as caught:
            self.download()
        self.assertEqual(str(caught.exception), "The clock is wrong. Set it first. rbench tried 3 times to go on "
                                                "with the download")

    def test_what_a_download_left_that_rbenchs_end_cut_short_is_removed(self):
        left = os.path.join(self.dest, "0123456789abcdef.part")
        others = ["runner.zip", "notes.part", "0123456789abcdef.part.txt", "0123456789ABCDEFG.part"]
        for name in others + [os.path.basename(left)]:
            with open(os.path.join(self.dest, name), "wb") as handle:
                handle.write(b"x")
        os.makedirs(os.path.join(self.dest, "fedcba9876543210.part"))          # a folder is none
        if os.name == "nt":
            with open(left, "rb"):
                fetch.remove_leftovers(self.dest)
                self.assertTrue(os.path.isfile(left), "another process still writes it")
        fetch.remove_leftovers(self.dest)
        self.assertEqual(sorted(os.listdir(self.dest)), sorted(others + ["fedcba9876543210.part"]))
        fetch.remove_leftovers(os.path.join(self.dest, "not there"))

    def test_a_server_that_breaks_off_every_time_comes_to_an_end(self):
        self.server.cuts = [1000] * 20
        with self.assertRaises(fetch.NetworkError) as caught:
            self.download()
        self.assertIn("rbench tried 3 times to go on with the download", str(caught.exception))
        self.assertEqual(len(self.server.asked), 4)
        self.assertEqual(files_in(self.dest), [])

    def test_a_rest_without_an_end_stops_at_the_limit(self):
        self.server.cuts, self.server.endless = [200000], True
        with self.assertRaises(fetch.SizeMismatch):
            self.download(expected_size=300000)
        self.assertEqual(files_in(self.dest), [])

    def test_a_busy_server_is_asked_again_and_a_refusal_ends_it(self):
        self.server.cuts = [200000, -503]
        self.download()
        self.assertEqual(len(self.server.asked), 3)
        self.server.asked, self.server.cuts = [], [200000, -404]
        with self.assertRaises(fetch.HttpError):
            self.download()
        self.assertEqual((len(self.server.asked), files_in(self.dest)), (2, []))
        # A download that has not begun fails at once: nothing is there to go on with.
        self.server.asked, self.server.cuts = [], [-503]
        with self.assertRaises(fetch.HttpError):
            self.download()
        self.assertEqual(len(self.server.asked), 1)

    def test_a_cancel_ends_the_pause_at_once(self):
        self.pauses((60,))
        for cancel in (threading.Event(), None):
            with self.subTest(event=cancel is not None):
                self.server.asked, self.server.cuts, asked = [], [200000], threading.Event()
                timers = []

                def progress(line=None, **_counts):
                    if line and "going on in 60 s" in line:
                        timers.append(threading.Timer(0.2, (cancel or asked).set))
                        timers[0].start()
                before = time.monotonic()
                with self.assertRaises(fetch.Cancelled):
                    self.download(progress=progress, cancel=cancel or asked.is_set)
                self.assertLess(time.monotonic() - before, 20)
                self.assertEqual((len(timers), len(self.server.asked), files_in(self.dest)), (1, 1, []))


class RecordedChains(TempMixin, unittest.TestCase):
    """The chain fixtures replayed through fetch with real host names (no network)."""

    def setUp(self):
        self.replay = fx.ReplayTransport()
        previous = fetch.set_transport(self.replay)
        self.addCleanup(fetch.set_transport, previous)
        self.pins = runtimes.load_pins()
        self.dest = self.temp()
        self.body = b"constructed payload " * 1000
        self.sha = hashlib.sha256(self.body).hexdigest()

    def hosts(self, name):
        return self.pins["items"][name]["hosts"]

    def run_chain(self, name, hosts):
        recorded = fx.chain(name)
        self.replay.add_chain(recorded, self.body)
        return fetch.download(recorded["hops"][0]["url"], self.dest, expected_size=len(self.body),
                              expected_sha256=self.sha, allowed_hosts=hosts)

    def test_nuget_chain_passes_with_the_d3d12_hosts(self):
        info = self.run_chain("nuget-d3d12", self.hosts("d3d12"))
        self.assertEqual(info["sha256"], self.sha)
        self.assertTrue(info["path"].endswith(".nupkg"))
        self.assertEqual(info["final_url"], self.pins["items"]["d3d12"]["url"])

    def test_dlss_raw_chain_passes_with_the_dlss_hosts(self):
        info = self.run_chain("dlss-raw", self.hosts("dlss"))
        self.assertEqual([hop["status"] for hop in info["chain"]], [302, 200])
        self.assertTrue(info["final_url"].startswith("https://raw.githubusercontent.com/NVIDIA/DLSS/"))
        self.assertTrue(info["url"].startswith(self.pins["items"]["dlss"]["base"]))

    def test_streamline_and_runner_release_chains_pass_and_drop_the_signed_query(self):
        info = self.run_chain("streamline-release", self.hosts("streamline"))
        self.assertNotIn("?", info["final_url"])
        self.assertTrue(all("?" not in hop["url"] for hop in info["chain"]))
        info = self.run_chain("runner-release", github.RELEASE_HOSTS)
        self.assertTrue(info["final_url"].startswith("https://release-assets.githubusercontent.com/"))

    def test_chains_to_other_hosts_are_refused_and_leave_nothing(self):
        for name, hosts in (("elsewhere", github.RELEASE_HOSTS), ("relative-elsewhere", self.hosts("dlss")),
                            ("downgrade", self.hosts("dlss"))):
            asked = len(self.replay.asked)
            with self.assertRaises(fetch.HostRefused, msg=name):
                self.run_chain(name, hosts)
            self.assertEqual(len(self.replay.asked), asked + 1, name)   # the refused target was never asked
            self.assertEqual(files_in(self.dest), [], name)

    def test_a_chain_is_refused_with_another_items_hosts(self):
        with self.assertRaises(fetch.HostRefused):
            self.run_chain("dlss-raw", self.hosts("d3d12"))
        with self.assertRaises(fetch.HostRefused):
            self.run_chain("streamline-release", self.hosts("dlss"))
        self.assertEqual(files_in(self.dest), [])

    def test_every_chain_fixture_says_whether_it_was_recorded(self):
        chains = fx.load("chains")
        for name, recorded in chains.items():
            if name == "about":
                continue
            self.assertIn("recorded", recorded, name)
            self.assertTrue(recorded.get("basis"), name)


class Signer(TempMixin, unittest.TestCase):
    def test_unsigned_file(self):
        if os.name != "nt":
            self.skipTest("Authenticode is a Windows check")
        path = os.path.join(self.temp(), "plain.dll")
        with open(path, "wb") as handle:
            handle.write(b"MZ" + b"\0" * 200)
        found = fetch.signer_of(path)
        self.assertIn(found["status"], ("unsigned", "invalid"))
        self.assertIsNone(found["signer"])

    def test_signed_python_executable(self):
        if os.name != "nt":
            self.skipTest("Authenticode is a Windows check")
        found = fetch.signer_of(sys.executable)
        if found["status"] != "valid":
            self.skipTest("this Python executable carries no embedded signature (%s)" % found["status"])
        self.assertEqual(found["code"], 0)
        self.assertTrue(found["signer"])


class AFreshWindows(unittest.TestCase):
    """Live, on a new virtual machine: adding a runner from GitHub failed with CERTIFICATE_VERIFY_FAILED. A fresh
    Windows holds few root certificates and fetches the others only when its own check meets them."""

    class Answer:
        status, reason = 200, "OK"

        def __init__(self):
            self.headers = {"content-type": "text/plain"}

    def transport(self, failures, learns=True):
        import ssl
        import urllib.error
        test = self
        made = fetch.UrllibTransport()
        made.calls, made.built, made.asked = 0, 0, []

        class Opener:
            def open(self, request, timeout=None):
                made.calls += 1
                if made.calls <= failures:
                    raise urllib.error.URLError(ssl.SSLCertVerificationError(
                        1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local "
                           "issuer certificate"))
                return test.Answer()

        def build():
            made.built += 1
            made._proxied = made._direct = Opener()

        made._build = build
        made._learn = lambda host, port, timeout: (made.asked.append((host, port)), learns)[1]
        build()
        made.built = 0
        return made

    def test_windows_is_asked_for_the_root_and_the_server_checked_again(self):
        made = self.transport(failures=1)
        answer = made.open("https://api.example.test/x", {}, 5)
        self.assertEqual(answer.status, 200)
        self.assertEqual((made.calls, made.built, made.asked), (2, 1, [("api.example.test", 443)]))
        made.open("https://api.example.test/y", {}, 5)              # trusted from then on: no second asking
        self.assertEqual(made.asked, [("api.example.test", 443)])

    def test_a_certificate_still_refused_is_said_with_what_to_do(self):
        made = self.transport(failures=5)
        with self.assertRaises(fetch.NetworkError) as caught:
            made.open("https://api.example.test/x", {}, 5)
        text = str(caught.exception)
        self.assertIn("Windows does not trust the certificate of api.example.test", text)
        self.assertIn("Windows Update", text)
        self.assertEqual(made.calls, 2)                             # one more try, not a loop
        with self.assertRaises(fetch.NetworkError):
            made.open("https://api.example.test/x", {}, 5)
        self.assertEqual(len(made.asked), 1)                        # Windows is asked once per server

    def test_when_windows_cannot_be_asked_nothing_is_tried_twice(self):
        made = self.transport(failures=5, learns=False)
        with self.assertRaises(fetch.NetworkError):
            made.open("https://api.example.test/x", {}, 5)
        self.assertEqual((made.calls, made.built), (1, 0))

    def test_no_certificates_means_windows_is_not_asked(self):
        self.assertFalse(fetch._let_windows_build_the_chain([]))


if __name__ == "__main__":
    unittest.main()
