# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""server.py over HTTP on 127.0.0.1 (no browser, no window): the one-time secret and the cookie, the Host, header
and origin checks (403), no CORS, the CSP, the page's files, request bodies, the event stream with Last-Event-ID,
api.log without query strings, and a clean stop."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import http.client
import json
import socket
import time
import unittest
import urllib.parse
from unittest import mock

import core_support
from rbench import api, events, hostbridge, server, tasks


class Client:
    def __init__(self, url):
        parts = urllib.parse.urlsplit(url)
        self.host, self.port, self.start = parts.hostname, parts.port, "/?" + parts.query
        self.cookie = None

    def request(self, method, path, body=None, headers=None, host=None, raw_body=None):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=30)
        try:
            sent = {"Host": host if host is not None else "%s:%d" % (self.host, self.port)}
            if self.cookie:
                sent["Cookie"] = self.cookie
            data = raw_body
            if body is not None:
                data = json.dumps(body).encode("utf-8")
                sent["Content-Type"] = "application/json"
            sent.update(headers or {})
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for key, value in sent.items():
                connection.putheader(key, value)
            if data is not None and "Content-Length" not in sent:
                connection.putheader("Content-Length", str(len(data)))
            connection.endheaders(data)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def login(self):
        status, headers, _ = self.request("GET", self.start)
        assert status == 303, status
        self.cookie = headers["Set-Cookie"].split(";")[0]
        return headers

    def json(self, method, path, body=None, headers=None):
        merged = {"X-Rbench": "1"} if method in ("POST", "PUT", "DELETE") else {}
        merged.update(headers or {})
        status, got, data = self.request(method, path, body, merged)
        return status, json.loads(data.decode("utf-8")) if data else None, got


class Base(unittest.TestCase):
    def setUp(self):
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)
        self.work = os.path.join(self.root, "data")
        os.makedirs(self.work)
        patcher = mock.patch.dict(os.environ, {"LOCALAPPDATA": os.path.join(self.root, "Local"),
                                               "APPDATA": os.path.join(self.root, "Roaming")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cfg = core_support.fake_config(self.work)
        self.emitter = events.Emitter()
        self.api = api.Api(self.cfg, emitter=self.emitter, bridge=hostbridge.NullBridge(),
                           registry=tasks.Registry())
        self.web = os.path.join(self.root, "web")
        os.makedirs(os.path.join(self.web, "views"))
        with open(os.path.join(self.web, "index.html"), "w", encoding="utf-8") as handle:
            handle.write("<!DOCTYPE html><title>rbench</title><script src=\"app.js\"></script>")
        with open(os.path.join(self.web, "app.js"), "w", encoding="utf-8") as handle:
            handle.write("document.title = 'rbench';\n")
        with open(os.path.join(self.web, "views", "runs.js"), "w", encoding="utf-8") as handle:
            handle.write("// the runs screen\n")
        self.logs = os.path.join(self.root, "logs")
        self.server = self.make_server()

    def make_server(self, **options):
        options.setdefault("web_dir", self.web)
        options.setdefault("log_dir", self.logs)
        options.setdefault("heartbeat_s", 0.3)
        options.setdefault("poll_s", 0.05)
        httpd = server.AppServer(self.api, **options)
        url = httpd.start()
        self.addCleanup(httpd.stop)
        self.client = Client(url)
        self.url = url
        return httpd


class Security(Base):
    def test_the_start_address_is_swapped_for_a_cookie_once(self):
        self.assertTrue(self.url.startswith("http://127.0.0.1:%d/?k=" % self.server.port))
        headers = self.client.login()
        self.assertEqual(headers["Location"], "/")
        flags = [part.strip() for part in headers["Set-Cookie"].split(";")]
        self.assertIn("HttpOnly", flags)
        self.assertIn("SameSite=Strict", flags)
        self.assertIn("Path=/", flags)
        self.assertEqual(self.client.json("GET", "/api/state")[0], 200)
        second = Client(self.url)
        status, _, body = second.request("GET", second.start)
        self.assertEqual(status, 403, "the secret works once")
        self.assertNotIn(b"Set-Cookie", body)
        status, headers, _ = second.request("GET", "/?k=wrong")
        self.assertEqual(status, 403)
        self.assertNotIn("Set-Cookie", headers)
        fresh = Client(self.server.new_secret())
        fresh.login()
        self.assertEqual(fresh.json("GET", "/api/state")[0], 200)

    def test_no_cookie_is_403(self):
        for path in ("/", "/app.js", "/api/state", "/api/events", "/api/nothing"):
            with self.subTest(path=path):
                status, headers, _ = self.client.request("GET", path)
                self.assertEqual(status, 403)
        self.client.cookie = "rbench_session=guessed"
        self.assertEqual(self.client.request("GET", "/api/state")[0], 403)

    def test_the_browsers_own_question_for_an_icon_is_no_error(self):
        """A browser asks for /favicon.ico by itself, with the session's cookie or without it, although the page
        names its icon. The answer is "no icon here" (204, nothing in it), not a 403 for every look at the page;
        everything else without the cookie is refused as before."""
        for cookie in (None, "rbench_session=guessed"):
            self.client.cookie = cookie
            for method in ("GET", "HEAD"):
                status, headers, body = self.client.request(method, "/favicon.ico")
                self.assertEqual((status, body, headers.get("Content-Length")), (204, b"", "0"), (cookie, method))
                self.assertEqual(headers["Content-Security-Policy"], server.CSP)
                self.assertNotIn("Set-Cookie", headers)
                self.assertNotIn("Access-Control-Allow-Origin", headers)
            self.assertEqual(self.client.request("GET", "/favicon.ico?size=32")[0], 204)
            # Nothing else is let through by it.
            for path in ("/", "/icons.svg", "/favicon.ico/", "/favicon.icon", "/views/favicon.ico", "/api/state"):
                self.assertEqual(self.client.request("GET", path)[0], 403, path)
            self.assertEqual(self.client.request("POST", "/favicon.ico", headers={"X-Rbench": "1"})[0], 403)
            self.assertEqual(self.client.request("GET", "/favicon.ico", host="rebind.example:%d" % self.server.port)[0],
                             403, "another host's page gets no answer at all")
        self.client.login()
        self.assertEqual(self.client.request("GET", "/favicon.ico")[0], 204, "with the session: the same answer")
        self.server.stop()
        with open(os.path.join(self.logs, "api.log"), encoding="utf-8") as handle:
            lines = [line.split(" ", 1)[1].rsplit(" ", 2)[0] for line in handle.read().splitlines()]
        self.assertEqual((lines.count("GET /favicon.ico 204"), lines.count("HEAD /favicon.ico 204")), (5, 2), lines)
        self.assertEqual(lines.count("GET /favicon.ico 403"), 2, "only the two that named another host")

    def test_a_wrong_host_is_403(self):
        self.client.login()
        port = self.server.port
        for host in ("localhost:%d" % port, "127.0.0.1:%d" % (port + 1), "127.0.0.1", "rebind.example:%d" % port,
                     "127.0.0.1:%d.example" % port, ""):
            with self.subTest(host=host):
                self.assertEqual(self.client.request("GET", "/api/state", host=host)[0], 403)
        status, _, _ = self.client.request("GET", Client(self.server.new_secret()).start, host="localhost:%d" % port)
        self.assertEqual(status, 403, "the start address too")

    def test_a_change_without_the_header_is_403(self):
        self.client.login()
        body = {"runs": ["alder"], "preset": "a", "zones": "1"}
        self.assertEqual(self.client.request("POST", "/api/jobs/plan", body)[0], 403)
        self.assertEqual(self.client.request("POST", "/api/jobs/plan", body, {"X-Rbench": "0"})[0], 403)
        self.assertEqual(self.client.request("PUT", "/api/settings", {})[0], 403)
        self.assertEqual(self.client.request("DELETE", "/api/runners/x")[0], 403)
        status, data, _ = self.client.json("POST", "/api/jobs/plan", body)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["schema"], "rbench-plan-1")

    def test_another_origin_is_403(self):
        self.client.login()
        for headers in ({"Origin": "http://evil.example"}, {"Origin": "http://localhost:%d" % self.server.port},
                        {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.client.json("POST", "/api/jobs/plan", {"runs": ["alder"]}, headers)[0], 403)
        same = {"Origin": self.server.origin, "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.client.json("POST", "/api/jobs/plan", {"runs": ["alder"], "preset": "a"}, same)[0],
                         200)

    def test_no_cors_and_the_csp_on_every_answer(self):
        self.client.login()
        answers = [self.client.request("GET", "/"), self.client.request("GET", "/api/state"),
                   self.client.request("GET", "/api/nothing"), self.client.request("POST", "/api/jobs/plan", {}),
                   self.client.request("OPTIONS", "/api/jobs", headers={"Origin": "http://evil.example",
                                                                        "Access-Control-Request-Method": "POST"})]
        for status, headers, _ in answers:
            with self.subTest(status=status):
                self.assertFalse([key for key in headers if key.lower().startswith("access-control-")])
                if status != 405 or "Content-Security-Policy" in headers:
                    self.assertEqual(headers["Content-Security-Policy"],
                                     "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
                    self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(answers[-1][0], 405)
        self.assertEqual(answers[1][1]["Cache-Control"], "no-store")

    def test_the_apis_answers_name_the_start_they_come_from(self):
        """A page left open from an earlier start of rbench notices by it that it is old (rbench/web/app.js)."""
        self.client.login()
        told = lambda path: self.client.request("GET", path)[1].get(server.START_HEADER)     # noqa: E731
        first = told("/api/state")
        self.assertTrue(first)
        self.assertEqual([told("/api/tasks"), told("/api/nothing")], [first, first], "an error of the API too")
        self.assertNotIn(first, (self.server.session, self.url), "it opens nothing")
        self.client.cookie = "rbench_session=guessed"
        self.assertIsNone(told("/api/state"), "who is refused is told nothing")
        self.make_server()
        self.client.login()
        self.assertNotEqual(told("/api/state"), first, "another start, another name")

    def test_several_browsers_may_open_the_page_at_once(self):
        """A browser opens six connections at a time. Here nobody takes one, as in the moment before the server comes
        to them: those of eight browsers wait in its queue. With Python's own queue of five, Windows refused the
        rest at once, and a page opened in the third browser at that moment lacked some of its files."""
        httpd = server._Server((server.HOST, 0), server.Handler)
        self.addCleanup(httpd.server_close)
        for _connection in range(8 * 6):
            waiting = socket.create_connection(httpd.server_address[:2], timeout=10)
            self.addCleanup(waiting.close)

    def test_it_listens_on_the_loopback_only(self):
        self.assertEqual(self.server._httpd.server_address[0], "127.0.0.1")


class Files(Base):
    def setUp(self):
        Base.setUp(self)
        self.client.login()

    def test_the_page_and_its_files(self):
        status, headers, body = self.client.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn(b"app.js", body)
        status, headers, body = self.client.request("GET", "/views/runs.js")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/javascript; charset=utf-8"))
        self.assertEqual(self.client.request("HEAD", "/app.js")[0], 200)

    def test_nothing_outside_the_page_folder(self):
        with open(os.path.join(self.root, "secret.txt"), "w") as handle:
            handle.write("not for the page")
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/views/..%5c..%5csecret.txt", "/.hidden",
                     "/C:/Windows/win.ini", "/views/", "/nothing.js", "//secret.txt"):
            with self.subTest(path=path):
                status, _, body = self.client.request("GET", path)
                self.assertEqual(status, 404, path)
                self.assertNotIn(b"not for the page", body)

    def test_a_build_without_the_page_has_a_placeholder(self):
        self.server.web_dir = os.path.join(self.root, "missing")
        status, headers, body = self.client.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"not part of this build", body)
        self.assertNotIn(b"<script", body)

    def test_request_bodies(self):
        status, data, _ = self.client.json("POST", "/api/jobs/plan", None)
        self.assertEqual(status, 400, data)
        status, _, body = self.client.request("POST", "/api/jobs/plan", raw_body=b"{not json",
                                              headers={"X-Rbench": "1", "Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"]["code"], "invalid")
        status, _, _ = self.client.request("POST", "/api/jobs/plan", raw_body=b"runs=alder",
                                           headers={"X-Rbench": "1",
                                                    "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(status, 415)
        status, _, _ = self.client.request("POST", "/api/jobs/plan", raw_body=b"{}",
                                           headers={"X-Rbench": "1", "Content-Type": "application/json",
                                                    "Content-Length": str(api.MAX_BODY_BYTES + 1)})
        self.assertEqual(status, 413)

    def test_a_body_nested_too_deep_is_refused_like_any_body_that_cannot_be_read(self):
        headers = {"X-Rbench": "1", "Content-Type": "application/json"}
        # The reader's own answer, whatever depth this Python gives up at: its RecursionError is no ValueError.
        with mock.patch.object(server.json, "loads", side_effect=RecursionError("maximum recursion depth exceeded")):
            status, _, body = self.client.request("PUT", "/api/advanced/page", raw_body=b"[[]]", headers=headers)
        self.assertEqual(status, 400, body)
        self.assertEqual(json.loads(body)["error"], {
            "code": "invalid", "message": "the request body is not JSON: it is nested too deep to read"})
        # A real one, 100,000 lists deep: refused (by the reader, or by the route if this Python reads it), never
        # answered as a crash, and the next request is served.
        deep = b"[" * 100000 + b"]" * 100000
        for method, path in (("PUT", "/api/advanced/page"), ("POST", "/api/advanced/table")):
            status, _, body = self.client.request(method, path, raw_body=deep, headers=headers)
            self.assertEqual((status, json.loads(body)["error"]["code"]), (400, "invalid"), path)
        self.assertEqual(self.client.json("GET", "/api/tasks")[0], 200)

    def test_routes_and_methods_over_http(self):
        self.assertEqual(self.client.json("GET", "/api/nothing")[0], 404)
        status, _, headers = self.client.json("DELETE", "/api/state")
        self.assertEqual((status, headers["Allow"]), (405, "GET"))
        self.assertEqual(self.client.json("POST", "/api/events")[0], 405)
        status, data, _ = self.client.json("GET", "/api/tasks")
        self.assertEqual((status, data), (200, []))


class Events(Base):
    def setUp(self):
        Base.setUp(self)
        self.client.login()
        self.addCleanup(self.close_streams)
        self.connections = []

    def close_streams(self):
        for connection in self.connections:
            connection.close()

    def open_stream(self, headers=None, path="/api/events"):
        connection = http.client.HTTPConnection(self.client.host, self.client.port, timeout=30)
        self.connections.append(connection)
        sent = {"Cookie": self.client.cookie}
        sent.update(headers or {})
        connection.request("GET", path, headers=sent)
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "text/event-stream; charset=utf-8")
        return response

    def read_events(self, response, count):
        found, record, comments = [], {}, []
        while len(found) < count:
            line = response.fp.readline().decode("utf-8")
            if line == "":
                break
            line = line.rstrip("\n")
            if line.startswith(":"):
                comments.append(line)
            elif line == "":
                if "data" in record:
                    found.append((int(record["id"]), record["event"], json.loads(record["data"])))
                record = {}
            else:
                key, _, value = line.partition(":")
                record[key] = value.strip()
        return found, comments

    def test_replay_from_last_event_id_then_live(self):
        for number in range(5):
            self.emitter.emit("stage", text="event %d" % number)
        response = self.open_stream({"Last-Event-ID": "2"})
        found, comments = self.read_events(response, 3)
        self.assertEqual([seq for seq, _type, _data in found], [3, 4, 5])
        self.assertEqual([data["data"]["text"] for _seq, _type, data in found], ["event 2", "event 3", "event 4"])
        self.assertTrue(all(kind == "stage" and data["seq"] == seq for seq, kind, data in found))
        self.emitter.emit("task_started", task="T000000aaaaaa", kind="download", runner=None)
        live, _ = self.read_events(response, 1)
        self.assertEqual(live[0][:2], (6, "task_started"))
        self.assertEqual(live[0][2]["data"]["task"], "T000000aaaaaa")

    def test_the_query_form_and_the_whole_history(self):
        for number in range(3):
            self.emitter.emit("stage", text="event %d" % number)
        found, _ = self.read_events(self.open_stream(path="/api/events?last=1"), 2)
        self.assertEqual([seq for seq, _type, _data in found], [2, 3])
        found, _ = self.read_events(self.open_stream(), 3)
        self.assertEqual([seq for seq, _type, _data in found], [1, 2, 3])

    def test_heartbeat_and_retry(self):
        response = self.open_stream({"Last-Event-ID": "0"})
        first = response.fp.readline().decode("utf-8")
        self.assertEqual(first, "retry: %d\n" % server.SSE_RETRY_MS)
        lines = [response.fp.readline().decode("utf-8") for _ in range(6)]
        self.assertTrue(any(line.startswith(": ping") for line in lines), lines)

    def test_stop_ends_the_streams(self):
        response = self.open_stream()
        response.fp.readline()
        core_support.wait_for(lambda: self.server.streams == 1, 10)
        began = time.monotonic()
        self.server.stop()
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(self.server.streams, 0)
        rest = response.fp.read()
        self.assertIsInstance(rest, bytes)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.client.port), timeout=2).close()


class Log(Base):
    def test_one_line_per_request_without_the_query(self):
        self.client.login()
        self.client.request("GET", "/api/runs?q=private-words&limit=1")
        self.client.request("GET", "/api/nothing")
        self.server.stop()
        with open(os.path.join(self.logs, server.LOG_NAME), encoding="utf-8") as handle:
            text = handle.read()
        secret = self.url.split("k=")[1]
        self.assertNotIn(secret, text)
        self.assertNotIn("private-words", text)
        self.assertIn(" GET /api/runs 200 ", text)
        self.assertIn(" GET /api/nothing 404 ", text)
        self.assertIn(" GET / 303 ", text)

    def test_the_log_rotates_five_times_two_megabytes(self):
        handler = self.server._handler
        self.assertEqual((handler.maxBytes, handler.backupCount), (2 * 1024 * 1024, 5))

    def test_a_crash_of_a_route_is_logged_with_its_traceback(self):
        self.client.login()
        with mock.patch.object(api.Api, "tasks_list", side_effect=ZeroDivisionError("boom")):
            status, data, _ = self.client.json("GET", "/api/tasks")
        self.assertEqual((status, data["error"]["code"]), (500, "internal"))
        self.server.stop()
        with open(os.path.join(self.logs, server.LOG_NAME), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("ZeroDivisionError: boom", text)
        self.assertIn("Traceback", text)


class OpenApp(unittest.TestCase):
    def test_the_launchers_session(self):
        root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, root)
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": os.path.join(root, "Local"),
                                          "APPDATA": os.path.join(root, "Roaming")}):
            cfg = core_support.fake_config(os.path.join(root, "data"))
            httpd, url = server.open_app(cfg, bridge=hostbridge.NullBridge(), registry=tasks.Registry())
            try:
                client = Client(url)
                client.login()
                status, data, _ = client.json("GET", "/api/state")
                self.assertEqual((status, data["fake"]), (200, True))
            finally:
                httpd.close(timeout_s=10)
        self.assertTrue(os.path.isfile(os.path.join(root, "data", "logs", server.LOG_NAME)))


if __name__ == "__main__":
    unittest.main()
