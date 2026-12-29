# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Verified downloads over HTTPS, each with an explicit list of the hosts it may touch.

Every request names its allowed hosts. The first URL and every redirect target are checked against that list
before a connection is made; a redirect to any other host raises HostRefused and nothing is read from it. Only
HTTPS is used (plain HTTP only to a loopback address that the list names, for tests). Redirects are followed here,
one hop at a time, never by the HTTP library.

download() streams into <dest>\\<random>.part, hashes while it writes, and only after the size and the SHA-256
match what the caller expects renames the file to its final name. Any failure, a cancel included, removes the
.part file, so a failed or cancelled download leaves nothing behind. When rbench itself ends in the
middle of one, the app removes the .part file at its next start (remove_leftovers).

A download that has begun and breaks off is taken up again a few times (RETRY_PAUSES_S): where it stopped when the
server says that the file is still the same one (an If-Range request with its ETag or Last-Modified), else from the
start.

Progress callbacks are called with keyword arguments that are fields of the task_progress event (bytes, total, line);
cancel is a threading.Event (or any callable returning True to stop).

    response = request(url, allowed_hosts)          # one answer, redirects followed under the allowlist
    info = download(url, folder, expected_size, expected_sha256, allowed_hosts, progress, cancel)
    signer_of(path)                                 # Authenticode status and signer name, no network

Standard library only.
"""

import ctypes
import hashlib
import http.client
import os
import re
import secrets
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__

USER_AGENT = "rbench/%s" % __version__
CHUNK = 1 << 16
MAX_REDIRECTS = 5
TIMEOUT_S = 30.0
DEFAULT_MAX_BYTES = 1 << 32           # a download without an expected size stops at 4 GiB
REDIRECTS = (301, 302, 303, 307, 308)
LOOPBACK = ("127.0.0.1", "::1", "localhost")
PROGRESS_EVERY_S = 0.25
RETRY_PAUSES_S = (2, 5, 10, 20, 30)   # the waits before a download that broke off is taken up again; then it fails
PASSING = (408, 429, 500, 502, 503, 504)      # answers of a server that is only busy: worth another try
CONTENT_RANGE = re.compile(r"bytes (\d+)-\d+/(\d+)$")
HEX64 = re.compile(r"^[0-9A-Fa-f]{64}$")


# ---------------------------------------------------------------- errors

class FetchError(Exception):
    """A request or download that failed. str() is a plain sentence for the user."""

    def __init__(self, message, url=None):
        super().__init__(message)
        self.url = url


class HostRefused(FetchError):
    """A URL (the first one or a redirect target) whose host or scheme the allowlist does not permit."""

    def __init__(self, url, host, allowed, why=None):
        shown = strip_query(url)
        if why:
            message = "refused %s: %s" % (shown, why)
        else:
            message = ("refused %s: %s is not one of the hosts this download may use (%s)"
                       % (shown, host or "an empty host", ", ".join(sorted(allowed)) or "none"))
        super().__init__(message, url)
        self.host = host
        self.allowed = tuple(sorted(allowed))


class HttpError(FetchError):
    """The server answered with a status that is not a success. .at is the address that gave the answer, the last one
    of a chain of redirects."""

    def __init__(self, url, status, reason="", headers=None, body=b"", at=None):
        super().__init__("the server answered %d %s for %s" % (status, reason or "", strip_query(url)), url)
        self.status = status
        self.reason = reason
        self.headers = dict(headers or {})
        self.body = body
        self.at = at or url


class NetworkError(FetchError):
    """No answer: the connection failed, timed out or broke off."""


class SizeMismatch(FetchError):
    """Not as many bytes as expected. .page: the server sent a web page (download() says so)."""
    page = False

    def __init__(self, url, expected, got, early=False):
        if early:
            message = "the server announces %s bytes for %s, %s were expected" % (got, strip_query(url), expected)
        else:
            message = "%s gave %s bytes, %s were expected" % (strip_query(url), got, expected)
        super().__init__(message, url)
        self.expected = expected
        self.got = got


class HashMismatch(FetchError):
    def __init__(self, url, expected, got):
        super().__init__("the file from %s has SHA-256 %s, %s was expected; it was deleted"
                         % (strip_query(url), got, expected), url)
        self.expected = expected
        self.got = got


class Cancelled(Exception):
    """The user cancelled (the cancel event was set). Whatever was half written has been removed."""

    def __init__(self, message="cancelled"):
        super().__init__(message)


# ---------------------------------------------------------------- small helpers

def is_cancelled(cancel):
    if cancel is None:
        return False
    is_set = getattr(cancel, "is_set", None)
    return bool(is_set() if is_set is not None else cancel())


def check_cancel(cancel):
    """Raise Cancelled when the cancel event is set."""
    if is_cancelled(cancel):
        raise Cancelled()


def strip_query(url):
    """The URL without query and fragment (signed redirect URLs carry tokens that belong in no record)."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "<unreadable address>"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def join(url, location):
    """The address that an answer of url sends on to; HostRefused when it cannot be read."""
    try:
        return urllib.parse.urljoin(url, location.strip())
    except ValueError:
        raise HostRefused(location, None, (), "the address cannot be read") from None


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_sha256(value):
    """A SHA-256 written in hex (either case, optionally "sha256:"-prefixed) in lower case; ValueError otherwise."""
    text = str(value or "").strip()
    if text.lower().startswith("sha256:"):
        text = text[7:]
    if not HEX64.match(text):
        raise ValueError("not a SHA-256 value: %r" % (value,))
    return text.lower()


def remove_quietly(path, attempts=20):
    """Delete a file; retried briefly because a virus scanner may hold a fresh file open for a moment."""
    for attempt in range(attempts):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            if attempt + 1 == attempts:
                return False
            time.sleep(0.1)
        except OSError:
            return False
    return False


def _host_key(host, port):
    return "[%s]:%d" % (host, port) if ":" in host else "%s:%d" % (host, port)


def allowed_set(allowed_hosts):
    """The allowlist as a set of lower-case "host" or "host:port" entries. It is required: an empty list is a
    programming error, not "anything goes"."""
    if isinstance(allowed_hosts, (str, bytes)):
        raise TypeError("allowed_hosts is a list of host names, not one string")
    allowed = {str(host).strip().lower() for host in (allowed_hosts or ()) if str(host).strip()}
    if not allowed:
        raise ValueError("allowed_hosts is required: name the hosts this request may use")
    return allowed


def check_url(url, allowed_hosts):
    """Raise HostRefused unless the URL may be requested under the allowlist: HTTPS (HTTP only for a loopback
    host), no user name in it, and its host (with the port when it is not the scheme's default) in the list.
    Hosts match exactly: no wildcards, no sub-domains."""
    allowed = allowed_set(allowed_hosts) if not isinstance(allowed_hosts, set) else allowed_hosts
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise HostRefused(url, None, allowed, "the address cannot be read") from None
    scheme = parts.scheme.lower()
    if parts.username is not None or parts.password is not None:
        raise HostRefused(url, host, allowed, "the address carries a user name or password")
    if not host:
        raise HostRefused(url, host, allowed, "the address has no host")
    if scheme == "https":
        default = 443
    elif scheme == "http" and host in LOOPBACK:
        default = 80
    else:
        raise HostRefused(url, host, allowed, "only HTTPS addresses are used (this one is %s)" % (scheme or "relative"))
    effective = port or default
    names = {_host_key(host, effective)}
    if effective == default:
        names.add(host)
    if not names & allowed:
        raise HostRefused(url, host, allowed)
    return parts


# ---------------------------------------------------------------- transport (one request, no redirects)

class Response:
    """One HTTP answer: status, headers (case-insensitive), the address asked, and the body as a stream."""

    def __init__(self, status, headers, url, stream, reason=""):
        self.status = int(status)
        self.reason = reason or ""
        self.headers = {str(key).lower(): str(value) for key, value in (headers or {}).items()}
        self.url = url
        self.chain = []
        self._stream = stream

    def header(self, name, default=None):
        return self.headers.get(name.lower(), default)

    def read(self, size):
        """The next bytes, at most size: those that have come, without waiting for so many, so that who reads can stop
        between two of them however slowly they come. b"" at the end."""
        if self._stream is None:
            return b""
        return getattr(self._stream, "read1", self._stream.read)(size)

    def close(self):
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.close()
            except (OSError, http.client.HTTPException):
                pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Hand every redirect back to the caller, its address unread (urllib then raises HTTPError, which carries the
    answer)."""

    def http_error_302(self, req, fp, code, msg, headers):
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _headers_dict(message):
    found = {}
    for key, value in message.items():
        key = key.lower()
        found[key] = value if key not in found else found[key] + ", " + value
    return found


def _server_chain(host, port, timeout):
    """The certificates a server presents, leaf first, as DER bytes, read WITHOUT trusting them (they are only
    handed to Windows to judge). [] when the server cannot be reached."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                chain = getattr(tls, "get_unverified_chain", None)
                if chain is not None:
                    return [bytes(item) for item in chain() or ()]
                leaf = tls.getpeercert(binary_form=True)
                return [leaf] if leaf else []
    except (OSError, ssl.SSLError, ValueError):
        return []


class _UsageMatch(ctypes.Structure):
    _fields_ = [("dwType", ctypes.c_uint32), ("cUsageIdentifier", ctypes.c_uint32),
                ("rgpszUsageIdentifier", ctypes.c_void_p)]


class _ChainPara(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("RequestedUsage", _UsageMatch)]


def _let_windows_build_the_chain(certificates):
    """Ask Windows to build the certificate chain of `certificates` (leaf first, DER). A fresh Windows holds only a
    few root certificates and fetches the others from Microsoft the first time ITS OWN certificate check meets
    them; Python's check reads Windows' store but never triggers that. Building the chain here does, so that the
    root is in the store for the real, verified connection that follows. Nothing is trusted by this call itself.
    True when Windows was asked."""
    if not certificates:
        return False
    try:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    except (AttributeError, OSError):
        return False
    encoding = 0x10001                                  # X509_ASN_ENCODING | PKCS_7_ASN_ENCODING
    crypt32.CertCreateCertificateContext.restype = ctypes.c_void_p
    crypt32.CertCreateCertificateContext.argtypes = [ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32]
    crypt32.CertOpenStore.restype = ctypes.c_void_p
    crypt32.CertOpenStore.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                                      ctypes.c_void_p]
    crypt32.CertAddEncodedCertificateToStore.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p,
                                                         ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    crypt32.CertGetCertificateChain.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                                ctypes.POINTER(_ChainPara), ctypes.c_uint32, ctypes.c_void_p,
                                                ctypes.POINTER(ctypes.c_void_p)]
    crypt32.CertFreeCertificateChain.argtypes = [ctypes.c_void_p]
    crypt32.CertFreeCertificateContext.argtypes = [ctypes.c_void_p]
    crypt32.CertCloseStore.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    leaf = store = None
    try:
        leaf = crypt32.CertCreateCertificateContext(encoding, certificates[0], len(certificates[0]))
        if not leaf:
            return False
        store = crypt32.CertOpenStore(ctypes.c_void_p(2), 0, None, 0, None)       # a store in memory
        for extra in certificates[1:]:
            if store:
                crypt32.CertAddEncodedCertificateToStore(store, encoding, extra, len(extra), 2, None)
        para = _ChainPara()
        para.cbSize = ctypes.sizeof(para)
        chain = ctypes.c_void_p()
        if crypt32.CertGetCertificateChain(None, leaf, None, store, ctypes.byref(para), 0, None,
                                           ctypes.byref(chain)) and chain:
            crypt32.CertFreeCertificateChain(chain)
        return True
    except (OSError, ValueError, ctypes.ArgumentError):
        return False
    finally:
        if leaf:
            crypt32.CertFreeCertificateContext(leaf)
        if store:
            crypt32.CertCloseStore(store, 0)


def learn_root_certificates(host, port=443, timeout=TIMEOUT_S):
    """Have Windows fetch the root certificate a server's chain ends in, when its store lacks it. True when
    Windows was asked (the caller then checks the server again, with full verification)."""
    return _let_windows_build_the_chain(_server_chain(host, port, timeout))


def _certificate_refused(error):
    reason = getattr(error, "reason", None) or error
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(reason)


CERTIFICATE_HELP = ("Windows does not trust the certificate of %s here. On a new Windows installation this usually "
                    "means Windows has not fetched that certificate yet: open https://%s once in Microsoft Edge or "
                    "run Windows Update, then try again. If the PC's clock is wrong, set it first.")


class UrllibTransport:
    """The real network: urllib with certificate checks, the system's proxy settings (never for loopback), and
    no redirect following."""

    def __init__(self):
        self._taught = set()            # hosts for which Windows was already asked to fetch its root certificate
        self._build()

    def _build(self):
        context = ssl.create_default_context()          # reads Windows' certificate store as it is now
        self._proxied = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=context))
        self._direct = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(),
                                                   urllib.request.HTTPSHandler(context=context))

    def _learn(self, host, port, timeout):
        return learn_root_certificates(host, port, timeout)

    def open(self, url, headers, timeout, method="GET"):
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        for attempt in (1, 2):
            opener = self._direct if host in LOOPBACK else self._proxied
            request = urllib.request.Request(url, headers=headers, method=method)
            try:
                answer = opener.open(request, timeout=timeout)
            except urllib.error.HTTPError as error:
                # The error object itself is the stream: it closes its body when it is collected.
                return Response(error.code, _headers_dict(error.headers or {}), url, error if error.fp else None,
                                str(error.reason or ""))
            except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as error:
                refused = _certificate_refused(error)
                if refused and attempt == 1 and parts.scheme == "https" and host not in self._taught:
                    # A fresh Windows lacks most root certificates until its own check has met them: let Windows
                    # fetch this server's, read its store again, and check the server once more, fully verified.
                    self._taught.add(host)
                    if self._learn(host, parts.port or 443, timeout):
                        self._build()
                        continue
                reason = getattr(error, "reason", None) or error
                if isinstance(error, http.client.InvalidURL):       # its text repeats the address with its query
                    reason = "the server sent an address that cannot be asked for"
                if refused:
                    raise NetworkError("could not reach %s: %s" % (host or url, CERTIFICATE_HELP % (host, host)),
                                       url) from None
                raise NetworkError("could not reach %s: %s" % (host or url, reason), url) from None
            return Response(answer.status, _headers_dict(answer.headers), url, answer, str(answer.reason or ""))


_transport = UrllibTransport()


def set_transport(transport):
    """Use another transport (tests replay recorded answers); returns the previous one. None restores the network."""
    global _transport
    previous = _transport
    _transport = transport if transport is not None else UrllibTransport()
    return previous


def get_transport():
    return _transport


def request(url, allowed_hosts, headers=None, method="GET", follow=True, timeout=TIMEOUT_S,
            max_redirects=MAX_REDIRECTS, cancel=None):
    """One answer for url. Redirects are followed (when follow) only to allowed hosts, at most max_redirects
    times; the returned Response has .chain = [{status, url}] (addresses without their query). The caller closes
    it. No credentials are ever sent, so nothing can leak to a redirect target."""
    allowed = allowed_set(allowed_hosts)
    sent = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    sent.update(headers or {})
    chain = []
    current = url
    for _hop in range(max_redirects + 1):
        check_cancel(cancel)
        check_url(current, allowed)
        response = _transport.open(current, sent, timeout, method)
        chain.append({"status": response.status, "url": strip_query(current)})
        if follow and response.status in REDIRECTS:
            location = response.header("location")
            response.close()
            if not location:
                raise FetchError("%s answered %d without saying where to go" % (strip_query(current), response.status),
                                 current)
            current = join(current, location)
            if response.status == 303:
                method = "GET"
            continue
        response.chain = chain
        return response
    raise FetchError("%s redirected more than %d times" % (strip_query(url), max_redirects), url)


def read_capped(response, max_bytes, cancel=None):
    """The whole body of a response, refused when it is longer than max_bytes."""
    parts, size = [], 0
    try:
        while True:
            check_cancel(cancel)
            block = response.read(CHUNK)
            if not block:
                break
            size += len(block)
            if size > max_bytes:
                raise FetchError("the answer from %s is larger than %d bytes" % (strip_query(response.url), max_bytes),
                                 response.url)
            parts.append(block)
    except (OSError, http.client.HTTPException) as error:
        raise NetworkError("the connection to %s broke off: %s" % (strip_query(response.url), error),
                           response.url) from None
    return b"".join(parts)


def get_bytes(url, allowed_hosts, max_bytes=1 << 20, headers=None, timeout=TIMEOUT_S, cancel=None):
    """A small file (a checksum list, a licence text) into memory. HttpError unless the answer is 200."""
    response = request(url, allowed_hosts, headers=headers, timeout=timeout, cancel=cancel)
    try:
        if response.status != 200:
            raise HttpError(url, response.status, response.reason, response.headers, read_capped(response, 1 << 16),
                            response.url)
        return read_capped(response, max_bytes, cancel)
    finally:
        response.close()


# ---------------------------------------------------------------- download

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _suffix(url):
    last = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
    suffix = os.path.splitext(last)[1].lower()
    return suffix if re.match(r"^\.[a-z0-9]{1,10}$", suffix) else ""


class _Reporter:
    def __init__(self, progress, total):
        self.progress = progress
        self.total = total
        self.last = 0.0

    def __call__(self, done, final=False):
        if self.progress is None:
            return
        now = time.monotonic()
        if final or now - self.last >= PROGRESS_EVERY_S:
            self.last = now
            self.progress(bytes=done, total=self.total)


_LEFTOVER = re.compile(r"^[0-9a-f]{16}\.part$")


def remove_leftovers(folder, before=None):
    """Remove the .part files of downloads into folder that rbench's end cut short: those last written before the
    time `before`, the app's start, so that no download of its own is among them (None: all). Windows keeps a file
    that another rbench process still writes."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        try:
            if _LEFTOVER.match(name) and (before is None or os.path.getmtime(path) < before):
                remove_quietly(path, attempts=5)
        except OSError:                             # gone meanwhile
            pass


def _wait(seconds, cancel):
    """A pause that a cancel ends at once (within 0.1 s when cancel is a function)."""
    until = time.monotonic() + seconds
    while not is_cancelled(cancel) and time.monotonic() < until:
        left = max(0.0, until - time.monotonic())
        if hasattr(cancel, "wait"):
            cancel.wait(left)
        else:
            time.sleep(min(0.1, left))
    check_cancel(cancel)


def _mark(response):
    """(the value to ask for the rest with, {header: value} that the rest's answer must not contradict) by which an
    answer names this very file: its ETag, but not a weak one, which other bytes may share, else its Last-Modified;
    then a weak ETag must be the same too. None when there is neither."""
    etag, date = response.header("etag", "").strip(), response.header("last-modified", "").strip()
    if etag and not etag.startswith("W/"):
        return etag, {"etag": etag}
    return (date, {"last-modified": date, **({"etag": etag} if etag else {})}) if date else None


def _ask(url, allowed, timeout, cancel, got, total, mark):
    """(answer, whether it goes on from byte got of the same file; else it holds the whole file). HttpError when the
    server has neither."""
    response = None
    if got and mark:
        response = request(url, allowed, headers={"Range": "bytes=%d-" % got, "If-Range": mark[0]}, timeout=timeout,
                           cancel=cancel)
        if response.status in (206, 416):
            part = CONTENT_RANGE.match(response.header("content-range", "").strip())
            if response.status == 206 and part and part.groups() == (str(got), str(total)) and \
                    all(response.header(name, value).strip() == value for name, value in mark[1].items()):
                return response, True
            response.close()                            # another part, or a part of another file
            response = None
    response = response or request(url, allowed, timeout=timeout, cancel=cancel)
    if response.status != 200:
        response.close()
        raise HttpError(url, response.status, response.reason, response.headers, at=response.url)
    return response, False


def _megabytes(count):
    return "%.1f MB" % (count / 1e6)


def download(url, dest_dir, expected_size=None, expected_sha256=None, allowed_hosts=(), progress=None, cancel=None,
             name=None, max_bytes=None, timeout=TIMEOUT_S, passing=PASSING):
    """Download url into dest_dir, verified.

    allowed_hosts is required: the hosts the first URL and every redirect may use (design 4.1 for runner releases,
    rbench/runtimes.json per runtime). The file is written as <random>.part, hashed while written, checked against
    expected_size (also against the announced length, before reading) and expected_sha256, and only then renamed to
    `name` or <sha256><suffix of the URL>. Any failure or a cancel removes the .part file and raises (HostRefused,
    HttpError, NetworkError, SizeMismatch, HashMismatch, Cancelled).

    When the connection breaks off after the download has begun, the file is asked for again after each pause of
    RETRY_PAUSES_S, and progress gets a line that says so. The pauses are counted over the whole download, so a server
    that breaks off time after time comes to an end. An answer whose status is not one of `passing` ends it at once.

    Returns {path, sha256, bytes, url, final_url, chain, seconds}; addresses are recorded without their query."""
    allowed = allowed_set(allowed_hosts)
    expected = normalize_sha256(expected_sha256) if expected_sha256 is not None else None
    if expected_size is not None:
        expected_size = int(expected_size)
        if expected_size < 0:
            raise ValueError("expected_size must not be negative")
    if name is not None and (not _NAME.match(name) or name.lower().endswith(".part")):
        raise ValueError("not a plain file name: %r" % (name,))
    limit = expected_size if expected_size is not None else int(max_bytes or DEFAULT_MAX_BYTES)
    check_cancel(cancel)
    os.makedirs(dest_dir, exist_ok=True)
    part = os.path.join(dest_dir, "%s.part" % secrets.token_hex(8))
    started = time.monotonic()
    response = None
    finished = begun = False
    got, total, mark, tries = 0, None, None, 0

    def say(line):
        if progress is not None:
            progress(bytes=got, total=report.total, line=line)

    try:
        with open(part, "xb") as handle:
            while True:
                try:
                    response, goes_on = _ask(url, allowed, timeout, cancel, got, total, mark)
                    if goes_on:
                        say("going on at %s" % _megabytes(got))
                    else:
                        announced = response.header("content-length")
                        total = int(announced) if announced and announced.strip().isdecimal() else None
                        if total is not None and expected_size is not None and total != expected_size:
                            raise SizeMismatch(url, expected_size, total, early=True)
                        if total is not None and total > limit:
                            raise SizeMismatch(url, "at most %d" % limit, total, early=True)
                        had, got, digest = got, 0, hashlib.sha256()
                        handle.seek(0)
                        handle.truncate()
                        mark = _mark(response) if total is not None else None
                        report = _Reporter(progress, total if total is not None else expected_size)
                        if begun:
                            say("starting again from the beginning%s" % (
                                ": the server does not offer the rest alone" if had else ""))
                        begun = True
                    while True:
                        check_cancel(cancel)
                        try:
                            block = response.read(CHUNK)
                        except (OSError, http.client.HTTPException) as error:
                            raise NetworkError("the download from %s broke off after %d bytes: %s"
                                               % (strip_query(response.url), got, error), url) from None
                        if not block:
                            break
                        got += len(block)
                        if got > limit:
                            raise SizeMismatch(url, expected_size if expected_size is not None else
                                               "at most %d" % limit, "more than %d" % limit)
                        digest.update(block)
                        handle.write(block)
                        report(got)
                    report(got, final=True)
                    if total is not None and got != total:
                        raise NetworkError("the download from %s ended after %d of %d bytes"
                                           % (strip_query(url), got, total), url)
                    break
                except (NetworkError, HttpError) as error:
                    if not begun or isinstance(error, HttpError) and error.status not in passing:
                        raise
                    if tries == len(RETRY_PAUSES_S):
                        raise NetworkError("%s. rbench tried %d times to go on with the download"
                                           % (str(error).rstrip("."), tries), url) from None
                    response.close()
                    pause = RETRY_PAUSES_S[tries]
                    tries += 1
                    say("the connection broke off at %s%s; going on in %g s (try %d of %d)" % (
                        _megabytes(got), " of %s" % _megabytes(report.total) if report.total else "", pause, tries,
                        len(RETRY_PAUSES_S)))
                    _wait(pause, cancel)
        if expected_size is not None and got != expected_size:
            raise SizeMismatch(url, expected_size, got)
        sha256 = digest.hexdigest()
        if expected is not None and sha256 != expected:
            raise HashMismatch(url, expected, sha256)
        check_cancel(cancel)
        final = os.path.join(dest_dir, name or (sha256 + _suffix(url)))
        os.replace(part, final)
        finished = True
        return {"path": final, "sha256": sha256, "bytes": got, "url": strip_query(url),
                "final_url": strip_query(response.url), "chain": list(response.chain),
                "seconds": round(time.monotonic() - started, 3)}
    except SizeMismatch as error:
        error.page = "html" in (response.header("content-type") or "").lower()
        raise
    finally:
        if response is not None:
            response.close()
        if not finished:
            remove_quietly(part)


# ---------------------------------------------------------------- Authenticode signer (Windows)

class _Guid(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


class _WintrustFileInfo(ctypes.Structure):
    _fields_ = [("cbStruct", ctypes.c_uint32), ("pcwszFilePath", ctypes.c_wchar_p), ("hFile", ctypes.c_void_p),
                ("pgKnownSubject", ctypes.c_void_p)]


class _WintrustData(ctypes.Structure):
    _fields_ = [("cbStruct", ctypes.c_uint32), ("pPolicyCallbackData", ctypes.c_void_p),
                ("pSIPClientData", ctypes.c_void_p), ("dwUIChoice", ctypes.c_uint32),
                ("fdwRevocationChecks", ctypes.c_uint32), ("dwUnionChoice", ctypes.c_uint32),
                ("pFile", ctypes.POINTER(_WintrustFileInfo)), ("dwStateAction", ctypes.c_uint32),
                ("hWVTStateData", ctypes.c_void_p), ("pwszURLReference", ctypes.c_wchar_p),
                ("dwProvFlags", ctypes.c_uint32), ("dwUIContext", ctypes.c_uint32),
                ("pSignatureSettings", ctypes.c_void_p)]


class _ProviderCert(ctypes.Structure):
    # The first two members of CRYPT_PROVIDER_CERT: its size and the certificate context.
    _fields_ = [("cbStruct", ctypes.c_uint32), ("pCert", ctypes.c_void_p)]


_UNSIGNED = {0x800B0100, 0x800B0003, 0x800B0001}   # TRUST_E_NOSIGNATURE, _SUBJECT_FORM_UNKNOWN, _PROVIDER_UNKNOWN


def signer_of(path):
    """Authenticode check of a file's embedded signature, without a window and without network access
    (revocation is not checked): {"status": "valid" | "unsigned" | "invalid" | "unavailable", "code", "signer"}.
    "signer" is the common name of the signing certificate (for example "Microsoft Corporation")."""
    if os.name != "nt":
        return {"status": "unavailable", "code": None, "signer": None}
    try:
        wintrust = ctypes.WinDLL("wintrust")
        crypt32 = ctypes.WinDLL("crypt32")
    except OSError:
        return {"status": "unavailable", "code": None, "signer": None}
    wintrust.WinVerifyTrust.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Guid), ctypes.POINTER(_WintrustData)]
    wintrust.WinVerifyTrust.restype = ctypes.c_long
    wintrust.WTHelperProvDataFromStateData.argtypes = [ctypes.c_void_p]
    wintrust.WTHelperProvDataFromStateData.restype = ctypes.c_void_p
    wintrust.WTHelperGetProvSignerFromChain.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int,
                                                        ctypes.c_uint32]
    wintrust.WTHelperGetProvSignerFromChain.restype = ctypes.c_void_p
    wintrust.WTHelperGetProvCertFromChain.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    wintrust.WTHelperGetProvCertFromChain.restype = ctypes.POINTER(_ProviderCert)
    crypt32.CertGetNameStringW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                           ctypes.c_wchar_p, ctypes.c_uint32]
    crypt32.CertGetNameStringW.restype = ctypes.c_uint32
    # WINTRUST_ACTION_GENERIC_VERIFY_V2
    action = _Guid(0x00AAC56B, 0xCD44, 0x11D0, (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE))
    info = _WintrustFileInfo(ctypes.sizeof(_WintrustFileInfo), os.path.abspath(path), None, None)
    data = _WintrustData()
    data.cbStruct = ctypes.sizeof(_WintrustData)
    data.dwUIChoice = 2                  # WTD_UI_NONE
    data.fdwRevocationChecks = 0         # WTD_REVOKE_NONE
    data.dwUnionChoice = 1               # WTD_CHOICE_FILE
    data.pFile = ctypes.pointer(info)
    data.dwStateAction = 1               # WTD_STATEACTION_VERIFY
    data.dwProvFlags = 0x1000 | 0x10     # WTD_CACHE_ONLY_URL_RETRIEVAL | WTD_REVOCATION_CHECK_NONE
    code = wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(data)) & 0xFFFFFFFF
    signer = None
    try:
        if code == 0 and data.hWVTStateData:
            provider = wintrust.WTHelperProvDataFromStateData(data.hWVTStateData)
            first = wintrust.WTHelperGetProvSignerFromChain(provider, 0, 0, 0) if provider else None
            cert = wintrust.WTHelperGetProvCertFromChain(first, 0) if first else None
            if cert and cert.contents.pCert:
                oid = ctypes.c_char_p(b"2.5.4.3")      # szOID_COMMON_NAME
                size = crypt32.CertGetNameStringW(cert.contents.pCert, 3, 0, oid, None, 0)   # CERT_NAME_ATTR_TYPE
                if size > 1:
                    buffer = ctypes.create_unicode_buffer(size)
                    crypt32.CertGetNameStringW(cert.contents.pCert, 3, 0, oid, buffer, size)
                    signer = buffer.value or None
    finally:
        data.dwStateAction = 2           # WTD_STATEACTION_CLOSE
        wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(data))
    if code == 0:
        status = "valid"
    elif code in _UNSIGNED:
        status = "unsigned"
    else:
        status = "invalid"
    return {"status": status, "code": code, "signer": signer}
