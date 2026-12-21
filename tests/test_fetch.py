# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""fetch: the host allowlist, verified downloads that leave no .part file behind, and the signer check.

Downloads run against a local server on 127.0.0.1 or replay constructed redirect chains (tests/fixtures/github);
nothing reaches the network."""
import os
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "fixtures", "github"))

import hashlib  # noqa: E402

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

        release = threading.Event()

        def slow(out):
            out.write(b"z" * 65536)
            out.flush()
            release.wait(5)
            out.write(b"z" * 65536)
        self.server.add("/slow", 200, {"Content-Length": str(2 * 65536)}, slow)
        cancel = threading.Event()

        def progress(**fields):
            cancel.set()
            release.set()
        with self.assertRaises(fetch.Cancelled):
            fetch.download(self.url("/slow"), self.dest, allowed_hosts=[self.server.host], cancel=cancel,
                           progress=progress)
        self.assertEqual(files_in(self.dest), [])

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
