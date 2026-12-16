# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import ctypes
import ctypes.wintypes as wt
import json
import subprocess
import threading
import time
import unittest

from rbench import pipe, winutil

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A client in another process: joins the pipe, sends one line, prints what it got back (or the error).
CLIENT = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from rbench import pipe
try:
    channel = pipe.connect(sys.argv[2], 10.0)
    channel.send({"hello": "from the client"})
    answer = channel.recv(timeout_s=5.0)
    print(json.dumps({"answer": answer}))
except Exception as error:
    print(json.dumps({"error": "%s: %s" % (type(error).__name__, error)}))
"""


def run_client(name):
    return subprocess.Popen([sys.executable, "-I", "-c", CLIENT, REPO, name], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=winutil.CREATE_NO_WINDOW)


def pipe_sddl_of(handle):
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetSecurityInfo.argtypes = [wt.HANDLE, ctypes.c_int, wt.DWORD] + [ctypes.c_void_p] * 4 + \
        [ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetSecurityInfo.restype = wt.DWORD
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.POINTER(wt.LPWSTR), ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    code = advapi32.GetSecurityInfo(handle, 6, 4, None, None, None, None, ctypes.byref(descriptor))   # kernel, DACL
    if code:
        raise OSError(code, "GetSecurityInfo")
    text = wt.LPWSTR()
    try:
        if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 4, ctypes.byref(text),
                                                                             None):
            raise OSError(ctypes.get_last_error(), "ConvertSecurityDescriptorToStringSecurityDescriptorW")
        return text.value
    finally:
        kernel32.LocalFree(descriptor)


def canonical_sddl(sddl):
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wt.LPCWSTR, wt.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.POINTER(wt.LPWSTR), ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
        raise OSError(ctypes.get_last_error(), "ConvertStringSecurityDescriptorToSecurityDescriptorW")
    text = wt.LPWSTR()
    try:
        advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 4, ctypes.byref(text), None)
        return text.value
    finally:
        kernel32.LocalFree(descriptor)


class Names(unittest.TestCase):
    def test_new_names_are_valid_and_unique(self):
        names = {pipe.new_name() for _ in range(50)}
        self.assertEqual(len(names), 50)
        for name in names:
            self.assertTrue(pipe.valid_name(name), name)
            self.assertTrue(name.startswith(pipe.PREFIX))

    def test_other_names_are_refused(self):
        for name in ("", "\\\\.\\pipe\\rbench-capture-", "\\\\.\\pipe\\rbench-capture-" + "0" * 31,
                     "\\\\.\\pipe\\rbench-capture-" + "A" * 32, "\\\\.\\pipe\\other-" + "0" * 32,
                     "\\\\server\\pipe\\rbench-capture-" + "0" * 32, "\\\\.\\pipe\\rbench-capture-" + "0" * 32 + "x",
                     None, 5):
            self.assertFalse(pipe.valid_name(name), name)
        with self.assertRaises(ValueError):
            pipe.Server("\\\\.\\pipe\\other")
        with self.assertRaises(ValueError):
            pipe.connect("\\\\.\\pipe\\other", 0.1)

    def test_security_descriptor(self):
        sid = pipe.user_sid()
        self.assertRegex(sid, r"^S-1-5-\d+(-\d+)*$")
        self.assertEqual(pipe.pipe_sddl(sid), "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;%s)" % sid)


class Pair(unittest.TestCase):
    """A server and a client in this process (two threads)."""

    def setUp(self):
        self.server = pipe.Server()
        self.addCleanup(self.server.close)
        self.client = None

    def connect(self):
        box = {}
        thread = threading.Thread(target=lambda: box.setdefault("c", pipe.connect(self.server.name, 5.0)))
        thread.start()
        channel = self.server.accept(5.0, expected_pid=os.getpid())
        thread.join(5.0)
        self.client = box["c"]
        self.addCleanup(self.client.close)
        return channel

    def test_round_trip_and_peer_ids(self):
        channel = self.connect()
        self.assertEqual(channel.client_pid(), os.getpid())
        self.assertEqual(self.client.server_pid(), os.getpid())
        self.client.send({"id": 1, "cmd": "hello"})
        self.assertEqual(channel.recv(timeout_s=2.0), {"id": 1, "cmd": "hello"})
        big = {"id": 2, "text": "x" * 300000}           # more than the pipe's buffer: written while read
        box = {}
        reader = threading.Thread(target=lambda: box.setdefault("m", self.client.recv(timeout_s=10.0)))
        reader.start()
        channel.send(big)
        reader.join(10.0)
        self.assertEqual(box.get("m"), big)

    def test_several_lines_in_one_write(self):
        channel = self.connect()
        self.client.send_bytes(b'{"a":1}\n{"b":2}\r\n{"c"')
        self.assertEqual(channel.recv(timeout_s=2.0), {"a": 1})
        self.assertEqual(channel.recv(timeout_s=2.0), {"b": 2})
        with self.assertRaises(pipe.PipeTimeout):
            channel.recv(timeout_s=0.2)
        self.client.send_bytes(b':3}\n')
        self.assertEqual(channel.recv(timeout_s=2.0), {"c": 3})

    def test_bad_lines(self):
        channel = self.connect()
        self.client.send_bytes(b'not json\n[1, 2]\n{"ok": true}\n')
        with self.assertRaises(pipe.BadMessage):
            channel.recv(timeout_s=2.0)
        with self.assertRaises(pipe.BadMessage):
            channel.recv(timeout_s=2.0)
        self.assertEqual(channel.recv(timeout_s=2.0), {"ok": True})

    def test_timeout_then_end_of_pipe(self):
        channel = self.connect()
        started = time.monotonic()
        with self.assertRaises(pipe.PipeTimeout):
            self.client.recv(timeout_s=0.3)
        self.assertLess(time.monotonic() - started, 2.0)
        channel.close()
        self.assertIsNone(self.client.recv(timeout_s=2.0))
        with self.assertRaises(pipe.PipeError):
            self.client.send({"late": True})

    def test_a_watched_handle_interrupts_a_read(self):
        channel = self.connect()
        event = ctypes.windll.kernel32.CreateEventW(None, True, False, None)
        self.addCleanup(ctypes.windll.kernel32.CloseHandle, event)
        threading.Timer(0.2, lambda: ctypes.windll.kernel32.SetEvent(event)).start()
        with self.assertRaises(pipe.Interrupted) as raised:
            channel.recv(timeout_s=5.0, watch=[event])
        self.assertEqual(raised.exception.index, 0)
        self.client.send({"after": 1})                    # the pipe still works after the cancelled read
        self.assertEqual(channel.recv(timeout_s=2.0), {"after": 1})

    def test_only_one_instance(self):
        with self.assertRaises(pipe.PipeError):
            pipe.Server(self.server.name)                   # FILE_FLAG_FIRST_PIPE_INSTANCE
        self.connect()
        with self.assertRaises(pipe.PipeError):
            pipe.connect(self.server.name, 0.5)             # one instance, already taken

    def test_the_pipe_has_the_explicit_dacl(self):
        text = pipe_sddl_of(self.server.channel.handle)
        # Windows writes well-known SIDs as aliases (the built-in administrator account as "LA"): compare with
        # the same descriptor made from the documented string; generic all (GA) is stored as file all (FA).
        self.assertEqual(text, canonical_sddl(pipe.pipe_sddl()).replace(";GA;", ";FA;"))
        self.assertTrue(text.startswith("D:P"), text)
        self.assertEqual(text.count("(A;"), 3)
        self.assertNotIn(";;;WD)", text)
        self.assertNotIn(";;;AN)", text)


class OtherProcesses(unittest.TestCase):
    def test_a_client_of_the_expected_process_is_served(self):
        server = pipe.Server()
        self.addCleanup(server.close)
        client = run_client(server.name)
        channel = server.accept(15.0, expected_pid=client.pid)
        self.assertEqual(channel.recv(timeout_s=10.0), {"hello": "from the client"})
        channel.send({"ok": True})
        out, err = client.communicate(timeout=15)
        self.assertEqual(json.loads(out), {"answer": {"ok": True}}, err)

    def test_a_client_whose_pid_is_not_the_brokers_is_refused(self):
        server = pipe.Server()
        self.addCleanup(server.close)
        expected = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"],
                                    stdin=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(expected.wait, 10)
        self.addCleanup(expected.kill)
        intruder = run_client(server.name)
        with self.assertRaises(pipe.PeerRefused):
            server.accept(4.0, expected_pid=expected.pid)
        self.assertIn(intruder.pid, server.refused)
        out, err = intruder.communicate(timeout=15)
        result = json.loads(out)                                 # disconnected, never answered: its write
        self.assertTrue("error" in result or result == {"answer": None}, result)   # fails or its read ends

    def test_the_wait_ends_when_a_watched_process_ends(self):
        server = pipe.Server()
        self.addCleanup(server.close)
        short = subprocess.Popen([sys.executable, "-I", "-c", "pass"], stdin=subprocess.DEVNULL,
                                 creationflags=winutil.CREATE_NO_WINDOW)
        started = time.monotonic()
        with self.assertRaises(pipe.Interrupted):
            server.accept(20.0, expected_pid=short.pid, watch=[int(short._handle)])
        self.assertLess(time.monotonic() - started, 10.0)
        short.wait(5)


if __name__ == "__main__":
    unittest.main()
