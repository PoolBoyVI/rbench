# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""webview2.py: placement by DPI, origins, the runtime check, the PNG writer, COM handler objects, the window's
thread calls and messages, and (with the WebView2 Runtime installed) a hidden WebView2 window over the app's
server: the page loads, receives the event stream, and cannot leave its origin."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ctypes
import json
import struct
import threading
import time
import unittest
import zlib
from unittest import mock

import core_support
from rbench import webview2

WINDOWS = sys.platform == "win32"
GAME_AND_RUNNER_IMAGES = ("vodka.exe", "kovak.exe", "yotikz.exe", "game_scarlett_master.exe",
                          "kelvaroq-engine.exe", "the launcher runner.exe")


def game_or_runner_running():
    from rbench import winutil
    try:
        return bool(winutil.processes_named(GAME_AND_RUNNER_IMAGES))
    except Exception:
        return False


def page_address(url):
    """The address without its fragment: the UI keeps its screen there (#/setup, #/home)."""
    return url.split("#", 1)[0]


def read_png(data):
    """(width, height, colour type, rows of bytes) of a PNG made by png_bytes; checks every chunk's CRC."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    position, chunks = 8, []
    while position < len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        body = data[position + 8:position + 8 + length]
        crc = struct.unpack(">I", data[position + 8 + length:position + 12 + length])[0]
        assert crc == zlib.crc32(kind + body) & 0xFFFFFFFF, kind
        chunks.append((kind, body))
        position += 12 + length
    width, height, depth, colour = struct.unpack(">IIBB", chunks[0][1][:10])
    raw = zlib.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    stride = width * 3 + 1
    rows = [raw[y * stride + 1:(y + 1) * stride] for y in range(height)]
    assert [kind for kind, _ in chunks][-1] == b"IEND" and depth == 8
    return width, height, colour, rows


class Placement(unittest.TestCase):
    FRAME_96 = (8, 31, 8, 8)

    def test_the_client_area_is_the_size_in_device_independent_pixels_times_the_scale(self):
        work = (0, 0, 3840, 2100)
        for dpi, scale in ((96, 1.0), (120, 1.25), (144, 1.5), (192, 2.0)):
            with self.subTest(dpi=dpi):
                frame = tuple(round(value * scale) for value in self.FRAME_96)
                placed = webview2.placement((1280, 800), dpi, work, frame)
                self.assertEqual(placed["client"], [round(1280 * scale), round(800 * scale)])
                self.assertEqual(placed["width"], placed["client"][0] + frame[0] + frame[2])
                self.assertEqual(placed["height"], placed["client"][1] + frame[1] + frame[3])
                self.assertFalse(placed["clamped"])
                self.assertEqual(placed["scale"], scale)
                # centred in the work area
                self.assertLessEqual(abs(placed["x"] * 2 + placed["width"] - 3840), 1)
                self.assertLessEqual(abs(placed["y"] * 2 + placed["height"] - 2100), 1)

    def test_a_small_screen_shrinks_the_window_into_the_work_area(self):
        work = (-1920, 40, 0, 1080)                 # a left monitor below a top taskbar
        placed = webview2.placement((1280, 800), 144, work, (12, 46, 12, 12))
        self.assertTrue(placed["clamped"])
        self.assertLessEqual(placed["width"], int(1920 * webview2.FILL_WORK_AREA))
        self.assertLessEqual(placed["height"], int(1040 * webview2.FILL_WORK_AREA))
        self.assertGreaterEqual(placed["x"], -1920)
        self.assertGreaterEqual(placed["y"], 40)
        self.assertLessEqual(placed["x"] + placed["width"], 0)
        self.assertLessEqual(placed["y"] + placed["height"], 1080)
        self.assertEqual(placed["client"], [placed["width"] - 24, placed["height"] - 58])

    def test_scale(self):
        self.assertEqual(webview2.scale(900, 96), 900)
        self.assertEqual(webview2.scale(900, 144), 1350)
        self.assertEqual(webview2.scale(601, 120), 751)


class Origins(unittest.TestCase):
    ORIGIN = "http://127.0.0.1:50123"

    def test_only_the_app_origin_is_inside(self):
        inside = ["http://127.0.0.1:50123/", "http://127.0.0.1:50123/runs?x=1#y", "HTTP://127.0.0.1:50123/a",
                  "blob:http://127.0.0.1:50123/0f0e-11"]
        outside = ["http://localhost:50123/", "http://127.0.0.1:50124/", "https://127.0.0.1:50123/",
                   "http://user@127.0.0.1:50123/", "http://127.0.0.1.example.com:50123/", "https://github.com/",
                   "file:///C:/x/y.html", "data:text/html,hello", "javascript:alert(1)", "about:blank",
                   "blob:https://github.com/0f", "", None, "http://[::1]:50123/", "ftp://127.0.0.1:50123/"]
        for url in inside:
            with self.subTest(url=url):
                self.assertTrue(webview2.same_origin(url, self.ORIGIN))
        for url in outside:
            with self.subTest(url=url):
                self.assertFalse(webview2.same_origin(url, self.ORIGIN))

    def test_frames_may_also_be_blank(self):
        self.assertTrue(webview2.same_origin("about:blank", self.ORIGIN, frame=True))
        self.assertTrue(webview2.same_origin("about:srcdoc", self.ORIGIN, frame=True))
        self.assertFalse(webview2.same_origin("https://example.com/", self.ORIGIN, frame=True))

    def test_the_start_secret_never_reaches_a_log(self):
        self.assertEqual(webview2.without_query(self.ORIGIN + "/?k=SECRET"), self.ORIGIN + "/")
        self.assertEqual(webview2.without_query(self.ORIGIN + "/runs#k=SECRET"), self.ORIGIN + "/runs")
        self.assertEqual(webview2.origin_of("http://127.0.0.1/x"), "http://127.0.0.1:80")
        self.assertEqual(webview2.origin_of("https://github.com/x"), "https://github.com:443")


class Runtime(unittest.TestCase):
    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)

    def test_simulated_missing_runtime(self):
        status = webview2.runtime_status([self.folder], simulate_missing=True)
        self.assertFalse(status["installed"])
        self.assertIsNone(status["version"])
        self.assertIn("GetAvailableCoreWebView2BrowserVersionString failed (simulated)", status["detail"])

    def test_the_loader_answers_first(self):
        loader = os.path.join(self.folder, webview2.LOADER_NAME)
        with open(loader, "wb") as handle:
            handle.write(b"constructed: never loaded here")
        self.assertEqual(webview2.find_loader([None, os.path.join(self.folder, "none"), self.folder]), loader)
        with mock.patch.object(webview2, "loader_version", return_value=("101.0.1210.39", 0)), \
                mock.patch.object(webview2, "registry_runtime", return_value=None):
            status = webview2.runtime_status([self.folder])
        self.assertEqual((status["installed"], status["version"], status["via"], status["loader"]),
                         (True, "101.0.1210.39", "loader", loader))
        # GetAvailableCoreWebView2BrowserVersionString fails (no runtime): not installed, whatever the registry says
        with mock.patch.object(webview2, "loader_version", return_value=(None, -2147024894)), \
                mock.patch.object(webview2, "registry_runtime", return_value={"version": "1.0", "client_dll": "x",
                                                                              "scope": "machine"}):
            status = webview2.runtime_status([self.folder])
        self.assertFalse(status["installed"])
        self.assertIn("0x80070002", status["detail"])
        self.assertIn("not installed", status["detail"])

    def test_without_a_loader_the_registry_answers(self):
        found = {"version": "101.0.1210.39", "client_dll": os.path.join(self.folder, "client.dll"), "scope": "user"}
        with mock.patch.object(webview2, "registry_runtime", return_value=found):
            status = webview2.runtime_status([self.folder])
        self.assertEqual((status["installed"], status["via"], status["client_dll"]), (True, "registry",
                                                                                      found["client_dll"]))
        with mock.patch.object(webview2, "registry_runtime", return_value=None):
            status = webview2.runtime_status([self.folder])
        self.assertEqual((status["installed"], status["via"]), (False, None))
        self.assertIn("not installed", status["detail"])

    @unittest.skipUnless(WINDOWS, "Windows only")
    def test_the_real_registry_lookup_has_the_documented_shape(self):
        found = webview2.registry_runtime()
        if found is None:
            self.skipTest("the WebView2 Runtime is not installed on this PC")
        self.assertEqual(set(found), {"version", "client_dll", "scope"})
        self.assertTrue(found["client_dll"].lower().endswith("embeddedbrowserwebview.dll"))
        self.assertTrue(os.path.isfile(found["client_dll"]))

    def test_the_download_page_is_microsofts(self):
        self.assertTrue(webview2.DOWNLOAD_PAGE.startswith("https://developer.microsoft.com/"))
        self.assertIn("webview2", webview2.DOWNLOAD_PAGE)


class Png(unittest.TestCase):
    def test_bgra_rows_become_an_rgb_png(self):
        width, height = 3, 2
        bgra = bytes([0, 0, 255, 255, 0, 255, 0, 255, 255, 0, 0, 255,
                      10, 20, 30, 255, 40, 50, 60, 255, 70, 80, 90, 0])
        w, h, colour, rows = read_png(webview2.png_bytes(width, height, bgra))
        self.assertEqual((w, h, colour), (3, 2, 2))
        self.assertEqual(rows[0], bytes([255, 0, 0, 0, 255, 0, 0, 0, 255]))
        self.assertEqual(rows[1], bytes([30, 20, 10, 60, 50, 40, 90, 80, 70]))
        with self.assertRaises(ValueError):
            webview2.png_bytes(4, 4, bgra)


@unittest.skipUnless(WINDOWS, "Windows only")
class ComHandlers(unittest.TestCase):
    IID_IUNKNOWN = "{00000000-0000-0000-C000-000000000046}"
    IID_IMARSHAL = "{00000003-0000-0000-C000-000000000046}"
    IID_HANDLER = "{4E8A3389-C9D8-4BD2-B6B5-124FEE6CC14D}"

    def qi(self, handler, iid):
        out = ctypes.c_void_p()
        hr = webview2.com_method(handler.ptr, 0, webview2.HRESULT, ctypes.POINTER(webview2.GUID),
                                 ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(webview2.GUID.of(iid)),
                                                                  ctypes.byref(out))
        return hr, out.value

    def test_query_interface_add_ref_release_and_invoke(self):
        calls, lines, seen = [], [], set()
        handler = webview2.Handler(lambda a, b: calls.append((a, b)), lines.append, seen_iids=seen)
        self.assertEqual(self.qi(handler, self.IID_IUNKNOWN), (0, handler.ptr))
        self.assertEqual(self.qi(handler, self.IID_HANDLER), (0, handler.ptr))
        hr, pointer = self.qi(handler, self.IID_IMARSHAL)
        self.assertEqual((hr, pointer), (webview2.E_NOINTERFACE, None))
        self.assertIn("4e8a3389-c9d8-4bd2-b6b5-124fee6cc14d", seen)
        self.assertEqual(webview2.com_addref(handler.ptr), 1)
        self.assertEqual(webview2.com_release(handler.ptr), 1)
        invoke = webview2.com_method(handler.ptr, 3, webview2.HRESULT, webview2.HRESULT, ctypes.c_void_p)
        self.assertEqual(invoke(-5, 1234), 0)
        self.assertEqual(calls, [(-5, 1234)])
        self.assertEqual(handler.calls, 1)

    def test_an_exception_never_crosses_the_com_boundary(self):
        lines = []

        def broken(a, b):
            raise RuntimeError("constructed failure")

        handler = webview2.Handler(broken, lines.append, invoke_type=webview2.INVOKE_EVENT_T)
        invoke = webview2.com_method(handler.ptr, 3, webview2.HRESULT, ctypes.c_void_p, ctypes.c_void_p)
        self.assertEqual(invoke(None, None), 0)
        self.assertEqual(lines, ["WebView2 handler error: RuntimeError: constructed failure"])

    def test_com_call_raises_on_a_failed_hresult(self):
        handler = webview2.Handler(lambda a, b: None, lambda text: None)
        with self.assertRaises(webview2.WebView2Error) as caught:
            webview2.com_call(handler.ptr, 0, [ctypes.POINTER(webview2.GUID), ctypes.POINTER(ctypes.c_void_p)],
                              ctypes.byref(webview2.GUID.of(self.IID_IMARSHAL)), ctypes.byref(ctypes.c_void_p()))
        self.assertIn("0x80004002", str(caught.exception))


@unittest.skipUnless(WINDOWS, "Windows only")
class HiddenWindow(unittest.TestCase):
    """A HostWindow that is never shown, served on a thread of its own."""

    def start(self, window):
        window.visible = False
        thread = threading.Thread(target=window.run, name="test-window", daemon=True)
        thread.start()
        self.assertTrue(window.created.wait(10))
        self.addCleanup(self.stop, window, thread)
        return thread

    def stop(self, window, thread):
        if window.alive:
            try:
                window.call(window.destroy, timeout=10)
            except webview2.WindowGone:
                pass
        thread.join(10)
        self.assertFalse(thread.is_alive())

    def test_calls_run_on_the_window_thread(self):
        window = webview2.HostWindow(title="rbench test")
        thread = self.start(window)
        self.assertEqual(window.call(threading.get_ident), thread.ident)
        with self.assertRaises(KeyError):
            window.call(lambda: {}["missing"])
        done = threading.Event()
        self.assertTrue(window.post(done.set))
        self.assertTrue(done.wait(10))
        self.assertIsNone(window.call(done.clear, wait=False))
        self.assertTrue(core_support.wait_for(lambda: not done.is_set(), 10))

    def test_the_size_follows_the_dpi(self):
        window = webview2.HostWindow(title="rbench test")
        self.start(window)
        dpi = window.call(window.dpi)
        client = window.call(window.client_size)
        placed = window.placed
        self.assertEqual(placed["dpi"], dpi)
        if not placed["clamped"]:
            self.assertEqual(client, [webview2.scale(1280, dpi), webview2.scale(800, dpi)])
        self.assertEqual(client, placed["client"])
        # WM_GETMINMAXINFO: at least 900 x 600 device-independent pixels of client area
        info = webview2.MINMAXINFO()
        window.call(webview2.api().SendMessageW, window.hwnd, webview2.WM_GETMINMAXINFO, 0,
                    ctypes.addressof(info))
        frame = window.call(window.frame, dpi)
        self.assertEqual(info.ptMinTrackSize.x, webview2.scale(900, dpi) + frame[0] + frame[2])
        self.assertEqual(info.ptMinTrackSize.y, webview2.scale(600, dpi) + frame[1] + frame[3])

    def test_close_hook_and_destroy(self):
        window = webview2.HostWindow(title="rbench test")
        asked = []
        window.on_close = lambda w: asked.append(w) and False
        thread = self.start(window)
        window.close()
        self.assertTrue(core_support.wait_for(lambda: asked, 10))
        self.assertTrue(window.alive)
        window.on_close = lambda w: True
        window.close()
        self.assertTrue(window.destroyed.wait(10))
        thread.join(10)
        with self.assertRaises(webview2.WindowGone):
            window.call(len, "x")
        self.assertFalse(window.post(len, "x"))

    def test_the_instance_property_finds_the_window(self):
        window = webview2.HostWindow(title="rbench test")
        value = 0x5EED0000 + os.getpid() % 0xFFFF
        window.set_prop(webview2.INSTANCE_PROP, value)
        activated = threading.Event()
        window.on_activate_request = lambda w: activated.set()
        self.start(window)
        self.assertEqual(webview2.find_windows(value), [window.hwnd])
        self.assertEqual(webview2.window_process_id(window.hwnd), os.getpid())
        self.assertEqual(webview2.find_windows(value + 1), [])
        webview2.api().PostMessageW(window.hwnd, webview2.activate_message(), 0, 0)
        self.assertTrue(activated.wait(10))

    def test_query_and_end_session_hooks(self):
        window = webview2.HostWindow(title="rbench test")
        seen = []
        window.on_query_end_session = lambda w, lparam: seen.append(("query", lparam)) or False
        window.on_end_session = lambda w, ending, lparam: seen.append(("end", ending, lparam))
        self.start(window)
        send = webview2.api().SendMessageW
        self.assertEqual(send(window.hwnd, webview2.WM_QUERYENDSESSION, 0, webview2.ENDSESSION_CLOSEAPP), 0)
        self.assertEqual(send(window.hwnd, webview2.WM_ENDSESSION, 0, webview2.ENDSESSION_CLOSEAPP), 0)
        self.assertEqual(seen, [("query", webview2.ENDSESSION_CLOSEAPP), ("end", False, webview2.ENDSESSION_CLOSEAPP)])


@unittest.skipUnless(WINDOWS, "Windows only")
class LiveWebView(unittest.TestCase):
    """The real WebView2 in a window that is never shown, over the app's server (fake configuration)."""

    @classmethod
    def setUpClass(cls):
        runtime = webview2.runtime_status()
        if not runtime["installed"]:
            raise unittest.SkipTest("the WebView2 Runtime is not installed on this PC: %s" % runtime["detail"])
        if game_or_runner_running():
            raise unittest.SkipTest("the game, a runner or Kelvaroq runs: the WebView2 test waits for another time")
        from rbench import hostbridge, server, tasks
        cls.root = core_support.temp_dir()
        cls.environ = mock.patch.dict(os.environ, {"LOCALAPPDATA": os.path.join(cls.root, "Local"),
                                                   "APPDATA": os.path.join(cls.root, "Roaming"),
                                                   "RBENCH_DATA_ROOT": os.path.join(cls.root, "data")})
        cls.environ.start()
        try:
            cfg = core_support.fake_config(os.path.join(cls.root, "data"))
            cls.server, url = server.open_app(cfg, bridge=hostbridge.NullBridge(), registry=tasks.Registry(),
                                              startup=False)
            cls.lines = []
            cls.window = webview2.WebViewWindow(url, os.path.join(cls.root, "data", "WebView2"), runtime,
                                                origin=cls.server.origin, log=cls.lines.append, visible=False)
            cls.blocked = []
            cls.window.on_blocked = lambda window, how, uri: cls.blocked.append((how, uri))
            cls.thread = threading.Thread(target=cls.window.run, name="test-webview", daemon=True)
            cls.thread.start()
            if not cls.window.ready.wait(60):
                raise AssertionError("the WebView2 did not start: %s" % cls.window.failed)
            origin = cls.server.origin + "/"
            if not core_support.wait_for(lambda: any(nav["ok"] and nav["uri"] == origin
                                                     for nav in cls.window.navigations), 60):
                raise AssertionError("the page did not load: %r" % cls.window.navigations)
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        window = getattr(cls, "window", None)
        if window is not None and window.alive:
            try:
                window.call(window.destroy, timeout=20)
            except (webview2.WindowGone, TimeoutError):
                pass
        if getattr(cls, "thread", None) is not None:
            cls.thread.join(20)
        if getattr(cls, "server", None) is not None:
            cls.server.close(timeout_s=10)
        cls.environ.stop()
        time.sleep(0.5)                     # the WebView2's own processes let go of its user data folder
        core_support.remove_dir(cls.root)

    def evaluate(self, script):
        return self.window.evaluate(script, timeout=20)

    def test_the_page_loads_from_its_origin_with_the_http_only_cookie(self):
        facts = self.evaluate("({href: location.href, cookie: document.cookie, title: document.title})")
        self.assertEqual(page_address(facts["href"]), self.server.origin + "/")
        self.assertNotIn("rbench_session", facts["cookie"])
        self.assertEqual(page_address(self.window.call(self.window.source)), self.server.origin + "/")
        self.assertFalse(any("k=" in line for line in self.lines), self.lines)

    def test_the_settings_read_back_as_set(self):
        facts = self.window.facts
        # IsScriptEnabled, IsWebMessageEnabled, AreDefaultScriptDialogsEnabled, IsStatusBarEnabled,
        # AreDevToolsEnabled, AreDefaultContextMenusEnabled, AreHostObjectsAllowed, IsZoomControlEnabled,
        # IsBuiltInErrorPageEnabled
        self.assertEqual(facts["settings"], [True, False, True, False, False, True, False, True, True])
        self.assertTrue(facts["parent_is_our_window"])
        self.assertEqual(facts["bounds"][2:], facts["client"])
        self.assertGreater(facts["browser_pid"], 0)
        self.assertTrue(facts["browser_version"])

    def test_the_page_receives_the_event_stream(self):
        self.evaluate(r"""(() => { const box = window.__test = {open: false, texts: []};
            const source = new EventSource('/api/events'); window.__testSource = source;
            source.onopen = () => { box.open = true; };
            source.addEventListener('stage', (event) => box.texts.push(JSON.parse(event.data).data.text));
            return true; })()""")
        self.assertTrue(core_support.wait_for(lambda: self.evaluate("window.__test.open"), 15))
        self.server.api.emitter.emit("stage", text="constructed stage text")
        self.assertTrue(core_support.wait_for(
            lambda: "constructed stage text" in self.evaluate("window.__test.texts"), 15))
        self.assertGreaterEqual(self.server.streams, 1)
        self.evaluate("window.__testSource.close(); true")

    def test_navigation_away_from_the_origin_is_cancelled(self):
        away = "http://localhost:%d/away" % self.server.port
        self.evaluate("location.href = %s; true" % json.dumps(away))
        self.assertTrue(core_support.wait_for(lambda: ("navigation", away) in self.blocked, 10))
        time.sleep(0.3)
        self.assertEqual(page_address(self.window.call(self.window.source)), self.server.origin + "/")
        frame = "https://example.com/frame"
        self.evaluate("(() => { const f = document.createElement('iframe'); f.src = %s; "
                      "document.body.appendChild(f); return true; })()" % json.dumps(frame))
        self.assertTrue(core_support.wait_for(lambda: ("frame", frame) in self.blocked, 10))

    def test_no_new_window_ever_opens(self):
        popup = "http://127.0.0.1:%d/popup" % self.server.port
        self.assertFalse(self.evaluate("window.open(%s) !== null" % json.dumps(popup)))
        self.assertTrue(core_support.wait_for(lambda: ("new_window", popup) in self.blocked, 10))

    def test_permissions_are_denied(self):
        self.evaluate("Notification.requestPermission().then((r) => { window.__permission = r; }); true")
        self.assertTrue(core_support.wait_for(lambda: self.evaluate("window.__permission || null"), 10))
        self.assertEqual(self.evaluate("window.__permission"), "denied")


if __name__ == "__main__":
    unittest.main()
