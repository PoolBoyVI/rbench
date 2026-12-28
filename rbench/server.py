# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The app's local HTTP server (design 2.3): the page (rbench/web), the API of api.py and the event stream.

Only this PC's page may use it:

  * it listens on 127.0.0.1 only, on a port the system picks;
  * every request must carry exactly "Host: 127.0.0.1:<port>" (a DNS-rebinding page names another host);
  * the launcher opens "/?k=<secret>": the secret works once, the server swaps it for an HttpOnly, SameSite=Strict
    cookie and redirects to "/", so the secret never sits in later URLs or in a log; every other request needs that
    cookie (403 without it), but for GET /favicon.ico, which a browser asks by itself and which says only "no
    icon here" (204);
  * POST, PUT and DELETE also need the header "X-Rbench: 1" (a form or an image of another page cannot set it)
    and, when the browser names one, their own origin; anything else is 403;
  * no CORS headers, ever; every answer has the CSP default-src 'self'; img-src 'self' data:;
    frame-ancestors 'none' and nosniff; API answers are not cached;
  * request bodies are JSON of at most api.MAX_BODY_BYTES;
  * the API's answers name the start of rbench they come from (START_HEADER).

GET /api/events is a Server-Sent-Events stream of the 7.3.4 envelopes: "id: <seq>", "event: <type>", "data:
<envelope>". A page that reconnects sends Last-Event-ID (EventSource does) or ?last=<seq> and gets what it
missed first (events.Emitter.replay), then the live events; a comment line every heartbeat keeps it open.

logs\api.log (rotated, 5 x 2 MB) gets one line per request: method, path without its query, status, time. Errors
of the server itself (status 500) add their traceback.
"""
import hmac
import http.server
import json
import logging
import logging.handlers
import mimetypes
import os
import queue
import secrets
import threading
import time
import traceback
import urllib.parse

from . import __version__, api as api_module, events, fileio, hostbridge, paths

HOST = "127.0.0.1"
COOKIE = "rbench_session"
HEADER = "X-Rbench"
START_HEADER = "X-Rbench-Start"     # which start of rbench answers: a page left open from an earlier one notices
CSP = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
LOG_NAME = "api.log"
LOG_BYTES = 2 * 1024 * 1024
LOG_BACKUPS = 5
HEARTBEAT_S = 15.0
SSE_RETRY_MS = 2000
REQUEST_TIMEOUT_S = 60
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MUTATING = ("POST", "PUT", "DELETE")
NESTED_TOO_DEEP = "it is nested too deep to read"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".json": "application/json",
         ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8", ".md": "text/markdown; charset=utf-8"}
PLACEHOLDER = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>rbench</title></head>
<body><h1>rbench %s</h1>
<p>The app's page is not part of this build (rbench/web has no index.html). The engine and its API run:
see GET /api/state.</p></body></html>
"""


def _same(a, b):
    return isinstance(a, str) and isinstance(b, str) and hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    # A browser opens six connections at a time, and Windows refuses at once what this queue cannot hold.
    request_queue_size = 128


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "rbench/" + __version__
    sys_version = ""
    protocol_version = "HTTP/1.0"
    timeout = REQUEST_TIMEOUT_S

    @property
    def app(self):
        return self.server.app

    # ------------------------------------------------------------ plumbing

    def log_message(self, format, *args):            # stderr is None in the windowed app: never print
        pass

    def log_request(self, code="-", size="-"):
        pass

    def _path_only(self):
        return urllib.parse.urlsplit(self.path).path or "/"

    def _send(self, status, body=b"", content_type="application/json; charset=utf-8", headers=None, api=True):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._common_headers(api)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)
        self._status = status

    def _common_headers(self, api=True):
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if api:
            self.send_header("Cache-Control", "no-store")

    def _error(self, status, code, message, headers=None):
        body = (json.dumps({"error": {"code": code, "message": message}}) + "\n").encode("utf-8")
        self._send(status, body, headers=headers)

    def _forbid(self, message):
        self._error(403, "refused", message)

    # ------------------------------------------------------------ the checks of design 2.3

    def _host_ok(self):
        return self.headers.get("Host") == self.app.host_header

    def _cookie(self):
        found = []
        for header in self.headers.get_all("Cookie") or []:
            for part in header.split(";"):
                name, _, value = part.strip().partition("=")
                if name == COOKIE:
                    found.append(value)
        return found

    def _cookie_ok(self):
        return any(_same(value, self.app.session) for value in self._cookie())

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if origin is not None and origin != self.app.origin:
            return False
        site = self.headers.get("Sec-Fetch-Site")
        return site in (None, "same-origin", "none")

    def _guard(self):
        """True when the request may go on; else the 403 (or the bootstrap redirect) is sent."""
        if not self._host_ok():
            self._forbid("wrong Host header: this server answers only to %s" % self.app.host_header)
            return False
        parts = urllib.parse.urlsplit(self.path)
        if parts.path == "/favicon.ico" and self.command in ("GET", "HEAD"):
            # A browser asks for this by itself, often without the session's cookie, although the page names its
            # icon (index.html). "No icon here" is the whole answer, the same for everyone: no error for the log.
            self._send(204, content_type=TYPES[".ico"], api=False, headers={"Cache-Control": "max-age=86400"})
            return False
        if parts.path == "/" and self.command == "GET" and parts.query:
            query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
            if "k" in query:
                self._bootstrap(query["k"][-1])
                return False
        if not self._cookie_ok():
            self._forbid("no session: open rbench from its own window")
            return False
        if not self._origin_ok():
            self._forbid("a request from another origin is refused")
            return False
        if self.command in MUTATING and self.headers.get(HEADER) != "1":
            self._forbid("a changing request needs the header %s: 1" % HEADER)
            return False
        return True

    def _bootstrap(self, secret):
        if not self.app.take_secret(secret):
            self._forbid("this start link was already used or is wrong: open rbench from its own window")
            return
        cookie = "%s=%s; HttpOnly; SameSite=Strict; Path=/" % (COOKIE, self.app.session)
        self._send(303, b"", content_type="text/plain; charset=utf-8",
                   headers={"Location": "/", "Set-Cookie": cookie})

    # ------------------------------------------------------------ methods

    def _handle(self):
        self._status = None
        started = time.perf_counter()
        try:
            if self._guard():
                path = self._path_only()
                if path == "/api" or path.startswith("/api/"):
                    self._api(path)
                elif self.command in ("GET", "HEAD"):
                    self._static(path)
                else:
                    self._error(405, "invalid", "%s is not allowed here" % self.command, headers={"Allow": "GET"})
        except (ConnectionError, TimeoutError):
            self._status = self._status or 499
        except Exception as error:                  # the answer of last resort
            self.app.log_error(self.command, self._path_only(), error)
            if self._status is None:                # nothing was sent yet (not a stream that broke)
                try:
                    self._error(500, "internal", "%s: %s" % (type(error).__name__, error))
                except OSError:
                    pass
        finally:
            self.app.log_line(self.command, self._path_only(), self._status, time.perf_counter() - started)

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = _handle

    def do_OPTIONS(self):                              # no CORS: a pre-flight is answered without its headers
        self._status = None
        started = time.perf_counter()
        try:
            if self._host_ok():
                self._error(405, "invalid", "cross-origin requests are not served", headers={"Allow": "GET, POST, "
                                                                                                    "PUT, DELETE"})
            else:
                self._forbid("wrong Host header")
        finally:
            self.app.log_line("OPTIONS", self._path_only(), self._status, time.perf_counter() - started)

    def _read_body(self):
        """The request's JSON (None when it has none), or raises ApiError."""
        if self.headers.get("Transfer-Encoding"):
            raise api_module.ApiError("invalid", "chunked bodies are not accepted: send Content-Length")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise api_module.ApiError("invalid", "Content-Length is not a number")
        if length < 0:
            raise api_module.ApiError("invalid", "Content-Length is negative")
        if length > api_module.MAX_BODY_BYTES:
            raise api_module.ApiError("invalid", "the request body is larger than %d bytes"
                                      % api_module.MAX_BODY_BYTES, status=413)
        if length == 0:
            return None
        kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if kind != "application/json":
            raise api_module.ApiError("invalid", "the request body must be application/json", status=415)
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise api_module.ApiError("invalid", "the request body is not JSON: %s" % error)
        except RecursionError:
            # Lists inside lists, thousands deep: the reader gives up. A body that cannot be read, like the others.
            raise api_module.ApiError("invalid", "the request body is not JSON: %s" % NESTED_TOO_DEEP)

    def _api(self, path):
        if self.command == "HEAD":
            self._error(405, "invalid", "HEAD is not served for the API", headers={"Allow": "GET, POST, PUT, "
                                                                                        "DELETE"})
            return
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
        if path == "/api/events":
            if self.command != "GET":
                self._error(405, "invalid", "the event stream is read with GET", headers={"Allow": "GET"})
                return
            self._events(query)
            return
        try:
            body = self._read_body() if self.command in MUTATING else None
        except api_module.ApiError as error:
            self._send(error.status, (json.dumps(error.body()) + "\n").encode("utf-8"))
            return
        response = self.app.api.handle(self.command, path, query, body)
        self._send(response.status, response.payload(), content_type=response.content_type,
                   headers=dict(response.headers, **{START_HEADER: self.app.start_id}))

    # ------------------------------------------------------------ the event stream

    def _events(self, query):
        emitter = self.app.api.emitter
        last = self.headers.get("Last-Event-ID")
        if last is None:
            values = query.get("last") or [None]
            last = values[-1]
        try:
            after = max(0, int(last)) if last not in (None, "") else 0
        except ValueError:
            after = 0
        subscriber = emitter.subscribe()
        self.app.stream_opened()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self._common_headers(api=False)
            self.end_headers()
            self._status = 200
            self._write("retry: %d\n: rbench events after %d, now %d\n\n" % (SSE_RETRY_MS, after, emitter.seq))
            sent = after
            for event in emitter.replay(after):
                self._write_event(event)
                sent = event["seq"]
            idle = 0.0
            while not self.app.stopping.is_set():
                try:
                    event = subscriber.get(timeout=self.app.poll_s)
                except queue.Empty:
                    idle += self.app.poll_s
                    if idle >= self.app.heartbeat_s:
                        self._write(": ping %d\n\n" % emitter.seq)
                        idle = 0.0
                    continue
                if event["seq"] <= sent:
                    continue
                self._write_event(event)
                sent = event["seq"]
                idle = 0.0
        finally:
            emitter.unsubscribe(subscriber)
            self.app.stream_closed()
            self.close_connection = True

    def _write(self, text):
        self.wfile.write(text.encode("utf-8"))
        self.wfile.flush()

    def _write_event(self, event):
        data = json.dumps(event, ensure_ascii=False, default=str)
        self._write("id: %d\nevent: %s\ndata: %s\n\n" % (event["seq"], event["type"], data))

    # ------------------------------------------------------------ the page's files

    def _static(self, path):
        root = self.app.web_dir
        relative = urllib.parse.unquote(path).lstrip("/") or "index.html"
        if relative.endswith("/"):
            relative += "index.html"
        parts = relative.replace("\\", "/").split("/")
        if any(part in ("", ".", "..") or ":" in part or part.startswith(".") for part in parts):
            self._error(404, "not_found", "no such file", headers=None)
            return
        index = os.path.join(root, "index.html") if root else None
        if parts == ["index.html"] and (not index or not os.path.isfile(index)):
            body = (PLACEHOLDER % __version__).encode("utf-8")
            self._send(200, body, content_type=TYPES[".html"], api=False, headers={"Cache-Control": "no-cache"})
            return
        target = os.path.join(root, *parts) if root else None
        if not target or not os.path.isfile(target) or not os.path.realpath(target).startswith(
                os.path.realpath(root) + os.sep):
            self._error(404, "not_found", "no such file: /%s" % "/".join(parts))
            return
        try:
            with open(target, "rb") as handle:
                body = handle.read()
        except OSError as error:
            self._error(404, "not_found", "the file cannot be read: %s" % (error.strerror or error))
            return
        extension = os.path.splitext(target)[1].lower()
        kind = TYPES.get(extension) or mimetypes.guess_type(target)[0] or "application/octet-stream"
        self._send(200, body, content_type=kind, api=False, headers={"Cache-Control": "no-cache"})


class AppServer:
    """The server of one app session. start() answers the first URL to open (with its one-time secret)."""

    def __init__(self, api, web_dir=WEB_DIR, log_dir=None, heartbeat_s=HEARTBEAT_S, poll_s=0.5, port=0):
        self.api = api
        self.web_dir = web_dir
        self.log_dir = log_dir if log_dir is not None else paths.logs_dir(api.cfg)
        self.heartbeat_s = heartbeat_s
        self.poll_s = poll_s
        self.wanted_port = port
        self.session = secrets.token_urlsafe(32)
        self.start_id = secrets.token_hex(8)            # no secret: it opens nothing
        self.stopping = threading.Event()
        self._secrets = set()
        self._lock = threading.Lock()
        self._streams = 0
        self._streams_done = threading.Condition(self._lock)
        self._httpd = None
        self._thread = None
        self._logger = None
        self._handler = None

    # ------------------------------------------------------------ addresses and the secret

    @property
    def port(self):
        return self._httpd.server_address[1] if self._httpd else None

    @property
    def host_header(self):
        return "%s:%d" % (HOST, self.port)

    @property
    def origin(self):
        return "http://%s:%d" % (HOST, self.port)

    def new_secret(self):
        """A new one-time start URL (the launcher opens it; the page then holds the cookie)."""
        secret = secrets.token_urlsafe(32)
        with self._lock:
            self._secrets.add(secret)
        return "%s/?k=%s" % (self.origin, secret)

    def take_secret(self, secret):
        with self._lock:
            for known in list(self._secrets):
                if _same(secret, known):
                    self._secrets.discard(known)
                    return True
        return False

    # ------------------------------------------------------------ the log

    def _open_log(self):
        logger = logging.getLogger("rbench.api.%d" % id(self))
        logger.propagate = False
        logger.setLevel(logging.INFO)
        try:
            # The file of this folder when it can be written, else one of this process beside it (fileio.log_path).
            path, problem = fileio.log_path(self.log_dir, LOG_NAME)
            if path is None:
                raise OSError(problem)
            handler = logging.handlers.RotatingFileHandler(path, maxBytes=LOG_BYTES,
                                                           backupCount=LOG_BACKUPS, encoding="utf-8", delay=True)
        except OSError:
            handler = logging.NullHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        self._logger, self._handler = logger, handler

    def log_line(self, method, path, status, seconds):
        if self._logger is not None:
            self._logger.info("%s %s %s %s %d ms", events.utc_now(), method, path, status if status else "-",
                              round(seconds * 1000))

    def log_error(self, method, path, error):
        if self._logger is not None:
            text = "".join(traceback.format_exception(type(error), error, error.__traceback__))
            self._logger.error("%s %s %s internal error\n%s", events.utc_now(), method, path, text.rstrip())

    # ------------------------------------------------------------ streams

    def stream_opened(self):
        with self._lock:
            self._streams += 1

    def stream_closed(self):
        with self._lock:
            self._streams -= 1
            self._streams_done.notify_all()

    @property
    def streams(self):
        with self._lock:
            return self._streams

    # ------------------------------------------------------------ start and stop

    def start(self):
        """Listen on 127.0.0.1 (a free port unless one was given) in a thread; returns the first start URL."""
        if self._httpd is not None:
            raise RuntimeError("the server already runs")
        self._open_log()
        self._httpd = _Server((HOST, self.wanted_port), Handler)
        self._httpd.app = self
        self.api.on_internal = self.log_error
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.2},
                                        name="rbench-server", daemon=True)
        self._thread.start()
        self.log_line("START", "/", 0, 0)
        return self.new_secret()

    def stop(self, timeout_s=5.0):
        """Stop listening, end the event streams (within about poll_s) and close the log."""
        self.stopping.set()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout_s)
        deadline = time.monotonic() + timeout_s
        with self._lock:
            while self._streams > 0 and time.monotonic() < deadline:
                self._streams_done.wait(max(0.0, deadline - time.monotonic()))
        if self._logger is not None:
            self.log_line("STOP", "/", 0, 0)
            self._logger.removeHandler(self._handler)
            self._handler.close()
            self._logger = None
        self._httpd = None

    def close(self, timeout_s=5.0):
        """The app's exit: the API's tasks and capture broker (api.shutdown), then the server."""
        try:
            self.api.shutdown(timeout_s)
        finally:
            self.stop(timeout_s)


def open_app(cfg, bridge=None, emitter=None, web_dir=WEB_DIR, startup=True, registry=None):
    """The app session of the launcher (WP-I): an Api over cfg and a started AppServer. Returns (server, url);
    open url in the window, and call server.close() at exit."""
    api = api_module.Api(cfg, emitter=emitter, bridge=bridge if bridge is not None else hostbridge.NullBridge(),
                         registry=registry)
    server = AppServer(api, web_dir=web_dir)
    url = server.start()
    if startup:
        api.startup()
    return server, url
