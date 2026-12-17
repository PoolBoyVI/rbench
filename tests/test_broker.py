# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The capture broker (rbench/broker.py), with the PresentMon stand-in of tests/fake_presentmon.py.

The broker runs here unelevated as `python fake_presentmon.py --broker <config>` (broker.run with the stand-in
tool and temporary folders); main() itself refuses to run as anything but rbench-capture.exe. For the parent
check this file can also be the app: `<exe> test_broker.py --app-child <config>` opens a broker session and
reports what happened, so the test can run it from a copy of the interpreter named rbench.exe."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import contextlib
import ctypes
import ctypes.wintypes as wt
import glob
import io
import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import uuid

from rbench import broker, capture, etw, pipe, presentmon, winutil
import fake_presentmon

HERE = os.path.abspath(__file__)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_kernel32.WaitForSingleObject.restype = wt.DWORD
_kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
_kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
_kernel32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.CreateDirectoryW.argtypes = [wt.LPCWSTR, ctypes.c_void_p]
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wt.LPCWSTR, wt.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]


def wait_exit(pid_or_handle, timeout_s, is_handle=False):
    """The exit code of a process once it ends within timeout_s, else None."""
    handle = pid_or_handle if is_handle else _kernel32.OpenProcess(0x00100000 | 0x1000, False, pid_or_handle)
    if not handle:
        return "gone"
    try:
        if _kernel32.WaitForSingleObject(handle, int(timeout_s * 1000)) != 0:
            return None
        code = wt.DWORD()
        _kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value
    finally:
        if not is_handle:
            _kernel32.CloseHandle(handle)


def end_pid(pid, created):
    """End a broker this test started (through its app child) when a test failed half-way: only the process with
    that id AND that creation time (winutil.process_start_time when it was registered), checked through the
    handle that ends it, because an id is reused once its process is gone."""
    if not created:
        return
    handle = _kernel32.OpenProcess(0x0001 | 0x1000, False, pid)     # PROCESS_TERMINATE | QUERY_LIMITED_INFORMATION
    if not handle:
        return
    try:
        times = [ctypes.c_uint64() for _ in range(4)]
        if _kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]) and times[0].value == created:
            _kernel32.TerminateProcess(handle, 9)
    finally:
        _kernel32.CloseHandle(handle)


def end_later(test, pid):
    """Register end_pid for a broker that runs now."""
    test.addCleanup(end_pid, pid, winutil.process_start_time(pid))


def csv_is_complete(path):
    with open(path, "rb") as handle:
        data = handle.read()
    text = data.decode("utf-8-sig")
    lines = text.split("\r\n")
    header = lines[0].split(",")
    rows = [line for line in lines[1:] if line]
    return data.endswith(b"\r\n") and all(len(row.split(",")) == len(header) for row in rows), len(rows)


def make_install_copy(folder, name):
    """A copy of this interpreter named `name` in folder (with its DLLs and a pyvenv.cfg pointing home), so a
    process whose image is <folder>\\<name> runs Python. Returns its path, or None when it cannot be made."""
    base = os.path.dirname(os.path.abspath(getattr(sys, "_base_executable", None) or sys.executable))
    source = os.path.join(base, "python.exe")
    if not os.path.isfile(source):
        return None
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, name)
    shutil.copyfile(source, target)
    for pattern in ("python*.dll", "vcruntime*.dll"):
        for dll in glob.glob(os.path.join(base, pattern)):
            if not os.path.exists(os.path.join(folder, os.path.basename(dll))):
                shutil.copyfile(dll, os.path.join(folder, os.path.basename(dll)))
    with open(os.path.join(folder, "pyvenv.cfg"), "w", encoding="utf-8") as handle:
        handle.write("home = %s\n" % base)
    check = subprocess.run([target, "-I", "-c", "import json, ctypes; print('ok')"], stdin=subprocess.DEVNULL,
                           capture_output=True, creationflags=winutil.CREATE_NO_WINDOW, timeout=60)
    return target if check.stdout.strip() == b"ok" else None


# ---------------------------------------------------------------- the app child

def app_child(config_path):
    """Act as the app: open a broker session (stand-in broker) and report into config["status"]."""
    with open(config_path, encoding="utf-8") as handle:
        config = json.load(handle)
    status = {"pid": os.getpid()}

    def report():
        with open(config["status"] + ".tmp", "w", encoding="utf-8") as handle:
            json.dump(status, handle)
        os.replace(config["status"] + ".tmp", config["status"])

    launch = fake_presentmon.broker_launcher(config["state"], config["staging"], log=config["log"],
                                             install_dir=config.get("install_dir"),
                                             target_pid=config.get("target_pid"), real_exe=config.get("real_exe"))
    session = capture.BrokerSession("rbench-capture.exe", launch=launch)
    try:
        status["hello"] = session.open(timeout_s=30)
    except capture.BrokerError as error:
        status["error"] = "%s: %s" % (type(error).__name__, error)
        status["broker_pid"] = launch.processes[0].pid if launch.processes else None
        status["broker_exit"] = launch.processes[0].wait(15) if launch.processes else None
        report()
        return 0
    status["broker_pid"] = session.pid
    if config["mode"] == "hello":
        session.close()
        status["broker_exit"] = launch.processes[0].wait(15)
        report()
        return 0
    cap = capture.BrokerCapture(config["run_dir"], config["process_name"], session=session)
    cap.start()
    status.update(capture_id=cap.capture_id, staging=cap._staging, started=True)
    report()
    time.sleep(120)                     # the test ends this process
    return 0


# ---------------------------------------------------------------- tests

class Requests(unittest.TestCase):
    def test_valid_requests(self):
        self.assertEqual(broker.check_request({"id": 1, "cmd": "hello"}), ("hello", {}))
        self.assertEqual(broker.check_request({"cmd": "cleanup"}), ("cleanup", {}))
        self.assertEqual(broker.check_request({"id": 2, "cmd": "start", "capture_id": "a-B-9" * 4,
                                               "process_name": "Game_x64.v2-shipping.EXE"}),
                         ("start", {"capture_id": "a-B-9" * 4, "process_name": "Game_x64.v2-shipping.EXE"}))
        for command in ("stop", "abort", "release"):
            self.assertEqual(broker.check_request({"id": 3, "cmd": command, "capture_id": "c" * 64}),
                             (command, {"capture_id": "c" * 64}))
        self.assertEqual(broker.check_request({"id": 2 ** 53 - 1, "cmd": "bye"}), ("bye", {}))

    def test_refused_requests(self):
        bad = [{}, {"cmd": "format"}, {"cmd": "HELLO"}, {"cmd": None}, {"cmd": ["hello"]},
               {"cmd": "hello", "exe": "C:\\work\\x.exe"}, {"cmd": "hello", "id": "1"}, {"cmd": "hello", "id": -1},
               {"cmd": "hello", "id": 1.5}, {"cmd": "hello", "id": True}, {"cmd": "hello", "id": 2 ** 53},
               {"cmd": "start", "capture_id": "x"}, {"cmd": "start", "process_name": "a.exe"},
               {"cmd": "start", "capture_id": "x", "process_name": "a.exe", "session": "other"},
               {"cmd": "start", "capture_id": "x" * 65, "process_name": "a.exe"},
               {"cmd": "start", "capture_id": "..", "process_name": "a.exe"},
               {"cmd": "start", "capture_id": "a/b", "process_name": "a.exe"},
               {"cmd": "start", "capture_id": "a\\b", "process_name": "a.exe"},
               {"cmd": "start", "capture_id": "a_b", "process_name": "a.exe"},
               {"cmd": "start", "capture_id": "ab\n", "process_name": "a.exe"},
               {"cmd": "start", "capture_id": "ab", "process_name": "a"},
               {"cmd": "start", "capture_id": "ab", "process_name": "a b.exe"},
               {"cmd": "start", "capture_id": "ab", "process_name": "..\\a.exe"},
               {"cmd": "start", "capture_id": "ab", "process_name": "a.exe --output_file x"},
               {"cmd": "start", "capture_id": "ab", "process_name": "%s.exe" % ("a" * 65)},
               {"cmd": "start", "capture_id": 5, "process_name": "a.exe"},
               {"cmd": "stop"}, {"cmd": "release", "capture_id": ""}]
        for message in bad:
            with self.assertRaises(broker.Refused, msg=repr(message)):
                broker.check_request(message)

    def test_arguments(self):
        name = pipe.new_name()
        self.assertEqual(broker.parse_args(["--pipe", name, "--parent", "12", "--parent-created", "345"]),
                         {"pipe": name, "parent": 12, "parent_created": 345})
        self.assertEqual(broker.parse_args(["--parent-created", "345", "--pipe", name, "--parent", "12"])["parent"], 12)
        for argv in ([], ["--pipe", name], ["--pipe", name, "--parent", "12", "--parent-created", "x"],
                     ["--pipe", "\\\\.\\pipe\\other", "--parent", "12", "--parent-created", "345"],
                     ["--pipe", name, "--parent", "-1", "--parent-created", "345"],
                     ["--pipe", name, "--pipe", name, "--parent", "12"],
                     ["--pipe", name, "--parent", "12", "--parent-created", "345", "--exe", "x"],
                     ["--pipe", name, "--parent", "12", "--presentmon", "345"]):
            with self.assertRaises(broker.Refused, msg=repr(argv)):
                broker.parse_args(argv)

    def test_main_runs_only_as_the_installed_broker(self):
        self.assertNotEqual(os.path.basename(broker.own_image()).lower(), broker.OWN_IMAGE)
        quiet = io.StringIO()
        with contextlib.redirect_stderr(quiet):
            code = broker.main(["--pipe", pipe.new_name(), "--parent", "1", "--parent-created", "1"])
        self.assertEqual(code, broker.EXIT_REFUSED)
        self.assertIn("runs only as the installed rbench-capture.exe", quiet.getvalue())


class Folders(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-test-broker-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_program_data_comes_from_windows(self):
        self.assertTrue(os.path.isabs(broker.program_data()))
        self.assertEqual(broker.default_staging_root(), os.path.join(broker.program_data(), "rbench", "capture"))
        self.assertEqual(broker.default_log_path(),
                         os.path.join(broker.program_data(), "rbench", "logs", "broker.log"))

    def test_a_junction_on_the_way_is_refused(self):
        import _winapi
        target = os.path.join(self.root, "target")
        os.makedirs(target)
        link = os.path.join(self.root, "link")
        _winapi.CreateJunction(target, link)
        self.assertEqual(broker.reparse_points_on(os.path.join(link, "capture")), [link])
        with self.assertRaises(broker.Refused):
            broker.prepare_staging_root(os.path.join(link, "capture"), check_owner=False)
        self.assertIn("junction", broker.untrusted_reason(os.path.join(link, "capture")))
        self.assertEqual(broker.reparse_points_on(os.path.join(target, "capture")), [])

    def test_the_owner_check(self):
        root = os.path.join(self.root, "rbench", "capture")
        if winutil.is_elevated():
            self.assertEqual(broker.prepare_staging_root(root), root)       # protected folders, owned by admins
            self.assertIn(broker.owner_sid(root), broker.TRUSTED_OWNERS)
            # a folder made by the user's own (unelevated) account is refused: use a temp copy with another owner
            other = os.path.join(self.root, "plain", "capture")
            os.makedirs(other)
            reason = broker.untrusted_reason(other)
            if broker.owner_sid(os.path.dirname(other)) in broker.TRUSTED_OWNERS:
                self.assertIsNone(reason)
            else:
                self.assertIn("is owned by", reason)
        else:
            with self.assertRaises((broker.Refused, OSError)):
                broker.prepare_staging_root(root)

    def test_the_protected_folder_lets_users_read_only(self):
        if not winutil.is_elevated():
            self.skipTest("not elevated: a folder only administrators may change could not be removed again")
        folder = os.path.join(self.root, "protected")
        broker._make_protected_dir(folder)
        import test_pipe
        handle = _open_dir(folder)
        self.addCleanup(_kernel32.CloseHandle, handle)
        text = test_pipe.pipe_sddl_of(handle)
        self.assertTrue(text.startswith("D:P"), text)
        self.assertIn("(A;OICI;FA;;;SY)", text)
        self.assertIn("(A;OICI;FA;;;BA)", text)
        self.assertIn("(A;OICI;0x1200a9;;;BU)", text)

    def test_the_log(self):
        path = os.path.join(self.root, "logs", "broker.log")
        log = broker.Log(path, check_owner=False)
        log("first line")
        log("second line")
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].endswith(" %d second line" % os.getpid()))
        quiet = broker.Log(None)
        quiet("nothing happens")


# ProgramData's own permissions (Users may add files and folders; CREATOR OWNER only for what is made inside):
# what a folder an installer makes there with "added" permissions inherits.
PROGRAMDATA_LIKE = ("(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICIIO;FA;;;CO)(A;OICI;0x1200a9;;;BU)"
                    "(A;CI;0x116;;;BU)")
USERS = "S-1-5-32-545"


def make_dir_with(path, sddl):
    """A folder made with the security descriptor sddl (owner and access list)."""
    descriptor = ctypes.c_void_p()
    if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
        raise OSError(ctypes.get_last_error(), sddl)
    try:
        class _SA(ctypes.Structure):
            _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wt.BOOL)]
        if not _kernel32.CreateDirectoryW(path, ctypes.byref(_SA(ctypes.sizeof(_SA), descriptor, False))):
            raise OSError(ctypes.get_last_error(), "the folder could not be made", path)
    finally:
        _kernel32.LocalFree(descriptor)
    return path


def sddl_of(path):
    import test_pipe
    handle = _open_dir(path)
    try:
        return test_pipe.pipe_sddl_of(handle)
    finally:
        _kernel32.CloseHandle(handle)


class Permissions(unittest.TestCase):
    """Only SYSTEM and Administrators may change the folders the elevated broker writes into."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-test-broker-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def need_elevation(self):
        if not winutil.is_elevated():
            self.skipTest("not elevated: folders owned by Administrators cannot be made")

    def test_loose_access_reads_the_access_list(self):
        folder = make_dir_with(os.path.join(self.root, "open"), "D:P" + PROGRAMDATA_LIKE + "(D;;FA;;;AN)")
        self.addCleanup(os.rmdir, folder)
        # Users may add files (counted); Users' read and CREATOR OWNER's entry for what is made inside are not;
        # a deny entry is not either.
        self.assertEqual(broker.loose_access(folder), [USERS])
        self.assertEqual(broker.loose_access(folder, broker._REPLACE_RIGHTS), [])
        no_list = make_dir_with(os.path.join(self.root, "no-list"), "D:NO_ACCESS_CONTROL")
        self.addCleanup(os.rmdir, no_list)
        self.assertEqual(broker.loose_access(no_list), ["everyone"])
        with self.assertRaises(OSError):
            broker.loose_access(os.path.join(self.root, "missing"))

    def test_a_root_others_may_write_into_gets_the_protected_permissions(self):
        self.need_elevation()
        pdata = make_dir_with(os.path.join(self.root, "pdata"), "O:BAD:P" + PROGRAMDATA_LIKE)
        parent = make_dir_with(os.path.join(pdata, "rbench"), "O:BA")          # inherits, as installers leave it
        root = make_dir_with(os.path.join(parent, "capture"), "O:BA")
        self.assertEqual(broker.loose_access(root), [USERS])
        lines = []
        self.assertEqual(broker.prepare_staging_root(root, log=lines.append), root)
        self.assertEqual(broker.loose_access(root), [])
        text = sddl_of(root)
        self.assertTrue(text.startswith("D:P"), text)
        self.assertIn("(A;OICI;0x1200a9;;;BU)", text)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("now has the protected permissions", lines[0])
        self.assertIn(USERS, lines[0])
        # The parent keeps its permissions: Users may add folders there, but not delete or replace the root.
        self.assertEqual(broker.loose_access(parent), [USERS])
        lines.clear()
        broker.prepare_staging_root(root, log=lines.append)
        self.assertEqual(lines, [], "nothing to change the second time")
        # A capture folder has its own protected list, whatever the root has.
        folder = os.path.join(root, "cap-1")
        broker.make_capture_folder(folder)
        self.assertEqual(broker.loose_access(folder), [])
        self.assertTrue(sddl_of(folder).startswith("D:P"))
        with self.assertRaises(OSError):
            broker.make_capture_folder(folder)                    # it must be new

    def test_a_parent_that_lets_others_replace_the_root_is_refused(self):
        self.need_elevation()
        parent = make_dir_with(os.path.join(self.root, "rbench"),
                               "O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;;0x10040;;;BU)")   # delete, delete child
        with self.assertRaises(broker.Refused) as caught:
            broker.prepare_staging_root(os.path.join(parent, "capture"))
        self.assertIn(USERS, str(caught.exception))
        self.assertIn("delete or change", str(caught.exception))

    def test_a_folder_someone_else_owns_is_left_alone(self):
        self.need_elevation()
        user = pipe.user_sid()
        if user in broker.TRUSTED_OWNERS:
            self.skipTest("this process runs as SYSTEM: no other owner to try")
        root = broker.prepare_staging_root(os.path.join(self.root, "rbench", "capture"))
        theirs = make_dir_with(os.path.join(root, "old-theirs"),
                               "O:%sD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;%s)" % (user, user))
        with open(os.path.join(theirs, "keep.txt"), "w", encoding="utf-8") as handle:
            handle.write("not the broker's")
        broker.make_capture_folder(os.path.join(root, "old-mine"))
        lines = []
        loop = broker.Broker(None, None, root, log=lines.append)
        self.assertTrue(loop.protected)
        self.assertEqual(loop._remove_stale_staging(), 1)
        self.assertEqual(os.listdir(root), ["old-theirs"])
        self.assertTrue(any("left old-theirs alone" in line and user in line for line in lines), lines)
        with self.assertRaises(broker.Refused) as caught:
            loop._cmd_start("old-theirs", "python.exe")
        self.assertIn("left alone", str(caught.exception))
        self.assertTrue(os.path.isfile(os.path.join(theirs, "keep.txt")))


def _open_dir(path):
    _kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD,
                                      wt.HANDLE]
    _kernel32.CreateFileW.restype = wt.HANDLE
    handle = _kernel32.CreateFileW(path, 0x00020000, 7, None, 3, 0x02000000, None)   # READ_CONTROL, backup sem.
    return handle


class InProcess(unittest.TestCase):
    """The broker's command loop on a thread, this test as the app at the other end of the pipe."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-test-broker-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = os.path.join(self.root, "state")
        self.staging = os.path.join(self.root, "staging")
        os.makedirs(self.staging)
        self.tool = fake_presentmon.FakeTool(self.state, target_pid=os.getpid())
        self.server = pipe.Server()
        self.addCleanup(self.server.close)
        box = {}
        joiner = threading.Thread(target=lambda: box.setdefault("c", pipe.connect(self.server.name, 5.0)))
        joiner.start()
        self.app = self.server.accept(5.0, expected_pid=os.getpid())
        joiner.join(5.0)
        self.lines = []
        self.broker = broker.Broker(box["c"], self.tool, self.staging, log=self.lines.append, idle_s=60,
                                    protected=False)
        self.addCleanup(box["c"].close)
        self.thread = threading.Thread(target=lambda: box.setdefault("exit", self.broker.serve()))
        self.thread.start()
        self.box = box
        self.addCleanup(self.finish)
        self.next_id = 0

    def finish(self):
        if self.thread.is_alive():
            self.app.close()
            self.thread.join(20)

    def ask(self, timeout_s=30.0, **message):
        self.next_id += 1
        self.app.send(dict(message, id=self.next_id))
        reply = self.app.recv(timeout_s=timeout_s)
        self.assertEqual(reply.get("id"), self.next_id, reply)
        return reply

    def test_hello(self):
        reply = self.ask(cmd="hello")
        self.assertEqual(reply["ok"], True)
        self.assertEqual(reply["broker"], broker.VERSION)
        self.assertEqual(reply["pid"], os.getpid())
        self.assertEqual(reply["presentmon"]["version"], presentmon.VERSION)
        self.assertEqual((reply["presentmon"]["sha256_ok"], reply["presentmon"]["signature"]), (True, "valid"))

    def test_hello_with_the_real_presentmon(self):
        # What the installed broker answers (design 10, step 4), with the real file: hash and signature only.
        exe = os.environ.get("RBENCH_TEST_PRESENTMON")
        if not exe or not os.path.isfile(exe):
            self.skipTest("set RBENCH_TEST_PRESENTMON to PresentMon %s to check it" % presentmon.VERSION)
        self.broker.tool = presentmon.Tool(exe)
        reply = self.ask(cmd="hello")
        self.assertEqual(reply["presentmon"], {"version": "2.6.1", "sha256_ok": True, "signature": "valid",
                                               "detail": ""})

    def test_unknown_commands_and_bad_arguments_are_refused(self):
        for message in ({"cmd": "format_disk"}, {"cmd": "start", "capture_id": "../../x", "process_name": "a.exe"},
                        {"cmd": "start", "capture_id": "x", "process_name": "a.exe", "exe": "C:\\work\\b.exe"},
                        {"cmd": "hello", "presentmon": "C:\\work\\pm.exe"}):
            self.assertEqual(self.ask(**message), {"ok": False, "error": "refused", "id": self.next_id})
        self.app.send_bytes(b"this is not json\n")
        self.assertEqual(self.app.recv(timeout_s=5.0), {"ok": False, "error": "refused"})
        self.app.send_bytes(b"[1, 2, 3]\n")
        self.assertEqual(self.app.recv(timeout_s=5.0), {"ok": False, "error": "refused"})
        self.assertTrue(self.ask(cmd="hello")["ok"], "the broker goes on after refusing")
        self.assertEqual(os.listdir(self.staging), [])

    def test_capture_cycle(self):
        reply = self.ask(cmd="start", capture_id="cap-1", process_name="python.exe")
        self.assertTrue(reply["ok"], reply)
        self.assertIsInstance(reply["qpc_started"], int)
        staging = os.path.join(self.staging, "cap-1")
        self.assertEqual(reply["staging"], staging)
        refused = self.ask(cmd="start", capture_id="cap-2", process_name="python.exe")
        self.assertEqual((refused["ok"], refused["error"]), (False, "refused"), "one capture at a time")
        self.assertFalse(self.ask(cmd="stop", capture_id="cap-2")["ok"])
        self.assertFalse(self.ask(cmd="cleanup")["ok"], "no clean-up while a capture runs")
        time.sleep(0.5)
        reply = self.ask(cmd="stop", capture_id="cap-1")
        self.assertTrue(reply["ok"], reply)
        record = reply["record"]
        self.assertEqual((record["ok"], record["problems"], record["capture_exit"], record["stop_exit"]),
                         (True, [], 0, 0))
        self.assertEqual(sorted(reply["files"]), sorted([presentmon.CSV_NAME, presentmon.STDOUT_NAME,
                                                         presentmon.STDERR_NAME]))
        complete, rows = csv_is_complete(os.path.join(staging, presentmon.CSV_NAME))
        self.assertTrue(complete)
        self.assertGreater(rows, 5)
        self.assertFalse(self.ask(cmd="stop", capture_id="cap-1")["ok"], "stopped once")
        self.assertTrue(self.ask(cmd="release", capture_id="cap-1")["ok"])
        self.assertFalse(os.path.exists(staging))
        self.assertFalse(self.ask(cmd="release", capture_id="cap-1")["ok"])
        self.assertEqual(self.tool.running(), [])
        self.assertFalse(self.tool.session_exists(presentmon.SESSION_NAME))

    def test_abort_keeps_what_was_captured(self):
        self.assertTrue(self.ask(cmd="start", capture_id="cap-a", process_name="python.exe")["ok"])
        time.sleep(0.3)
        reply = self.ask(cmd="abort", capture_id="cap-a")
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(reply["record"]["aborted"])
        self.assertIn(presentmon.CSV_NAME, reply["files"])
        self.assertEqual(self.tool.running(), [])

    def test_a_failing_start_is_reported(self):
        self.tool.modes = "exit-at-once"
        reply = self.ask(cmd="start", capture_id="cap-f", process_name="python.exe")
        self.assertEqual((reply["ok"], reply["error"]), (False, "failed"))
        self.assertIn("exit code 6", reply["message"])
        self.assertFalse(os.path.exists(os.path.join(self.staging, "cap-f")))

    def test_cleanup_ends_a_leftover_session_and_old_staging(self):
        fake_presentmon.write_json(fake_presentmon.session_file(self.state, presentmon.SESSION_NAME), {"owner": 1})
        os.makedirs(os.path.join(self.staging, "old-capture"))
        os.makedirs(os.path.join(self.staging, "not_an_id"))
        reply = self.ask(cmd="cleanup")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["found"], {"processes": 0, "session": True})
        self.assertEqual(reply["staging_removed"], 1)
        self.assertEqual(os.listdir(self.staging), ["not_an_id"])
        self.assertFalse(self.tool.session_exists(presentmon.SESSION_NAME))

    def test_bye_ends_an_active_capture_and_the_loop(self):
        self.assertTrue(self.ask(cmd="start", capture_id="cap-b", process_name="python.exe")["ok"])
        self.assertTrue(self.ask(cmd="bye")["ok"])
        self.thread.join(20)
        self.assertEqual(self.box["exit"], broker.EXIT_OK)
        self.assertEqual(self.tool.running(), [])
        self.assertFalse(self.tool.session_exists(presentmon.SESSION_NAME))

    def test_the_end_of_the_pipe_ends_an_active_capture(self):
        self.assertTrue(self.ask(cmd="start", capture_id="cap-e", process_name="python.exe")["ok"])
        self.app.close()
        self.thread.join(20)
        self.assertEqual(self.box["exit"], broker.EXIT_OK)
        self.assertEqual(self.tool.running(), [])
        self.assertTrue(any("closed the pipe" in line for line in self.lines), self.lines)
        complete, _ = csv_is_complete(os.path.join(self.staging, "cap-e", presentmon.CSV_NAME))
        self.assertTrue(complete)


class Idle(unittest.TestCase):
    def test_idle_exit(self):
        server = pipe.Server()
        self.addCleanup(server.close)
        box = {}
        joiner = threading.Thread(target=lambda: box.setdefault("c", pipe.connect(server.name, 5.0)))
        joiner.start()
        server.accept(5.0, expected_pid=os.getpid())
        joiner.join(5.0)
        self.addCleanup(box["c"].close)
        root = tempfile.mkdtemp(prefix="rbench-test-broker-")
        self.addCleanup(shutil.rmtree, root, True)
        loop = broker.Broker(box["c"], fake_presentmon.FakeTool(os.path.join(root, "state")), root, idle_s=0.8,
                             protected=False)
        started = time.monotonic()
        self.assertEqual(loop.serve(), broker.EXIT_OK)
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertEqual(broker.IDLE_EXIT_S, 1800)


class BrokerProcessHelpers:
    """Start brokers (and app children that start them) as processes of their own; needs self.root, self.state,
    self.staging and self.log."""

    def launcher(self, **options):
        launch = fake_presentmon.broker_launcher(self.state, self.staging, log=self.log, **options)

        def reap():
            for process in launch.processes:
                if process.poll() is None:
                    process.kill()
                process.wait(10)
        self.addCleanup(reap)
        return launch

    def read_log(self):
        try:
            with open(self.log, encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            return ""

    def run_app(self, mode, exe=None, install_dir=None, timeout_s=60.0, **extra):
        self.runs = getattr(self, "runs", 0) + 1
        config = {"state": self.state, "staging": self.staging, "log": self.log, "install_dir": install_dir,
                  "mode": mode, "status": os.path.join(self.root, "status-%d.json" % self.runs),
                  "run_dir": os.path.join(self.root, "run"), "process_name": "python.exe", "target_pid": None}
        config.update(extra)
        path = os.path.join(self.root, "app-%d.json" % self.runs)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(config, handle)
        errors = os.path.join(self.root, "app-%d.err" % self.runs)
        with open(errors, "wb") as err:
            app = subprocess.Popen([exe or sys.executable, "-I", HERE, "--app-child", path],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                                   creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(lambda: app.poll() is None and (app.kill(), app.wait(10)))
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if os.path.isfile(config["status"]):
                with open(config["status"], encoding="utf-8") as handle:
                    status = json.load(handle)
                if status.get("broker_pid"):
                    end_later(self, status["broker_pid"])
                return app, status
            if app.poll() is not None:
                with open(errors, encoding="utf-8", errors="replace") as handle:
                    self.fail("the app child ended without a status: %s" % handle.read())
            time.sleep(0.05)
        self.fail("the app child wrote no status within %.0f s" % timeout_s)

    def session_window(self, pid, timeout_s=10.0):
        hwnd = None
        deadline = time.monotonic() + timeout_s
        while hwnd is None and time.monotonic() < deadline:
            hwnd = broker.find_session_window(pid)
            if hwnd is None:
                time.sleep(0.05)
        return hwnd


class Processes(BrokerProcessHelpers, unittest.TestCase):
    """The broker as a process of its own (stand-in for the elevated rbench-capture.exe)."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-test-broker-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = os.path.join(self.root, "state")
        os.makedirs(self.state)
        self.staging = os.path.join(self.root, "staging")
        self.log = os.path.join(self.root, "broker.log")

    def test_parent_death_aborts_the_capture_and_the_broker_exits_within_5_s(self):
        app, status = self.run_app("capture")
        self.assertTrue(status.get("started"), status)
        broker_pid = status["broker_pid"]
        handle = _kernel32.OpenProcess(0x00100000 | 0x1000, False, broker_pid)
        self.assertTrue(handle)
        try:
            time.sleep(0.5)
            app.kill()                       # this test started the app child
            killed = time.monotonic()
            code = wait_exit(handle, 5.0, is_handle=True)
            took = time.monotonic() - killed
        finally:
            _kernel32.CloseHandle(handle)
        self.assertEqual(code, broker.EXIT_PARENT_GONE, self.read_log())
        self.assertLess(took, 5.0)
        tool = fake_presentmon.FakeTool(self.state)
        self.assertEqual(tool.running(), [], "the stand-in PresentMon was stopped")
        self.assertFalse(tool.session_exists(presentmon.SESSION_NAME))
        log = self.read_log()
        self.assertIn("the app's process has ended", log)
        self.assertIn("aborted", log)
        complete, rows = csv_is_complete(os.path.join(status["staging"], presentmon.CSV_NAME))
        self.assertTrue(complete)

    def test_wm_endsession_stops_the_capture_in_order_and_the_broker_exits(self):
        launch = self.launcher(target_pid=os.getpid())
        session = capture.BrokerSession("rbench-capture.exe", launch=launch)
        session.open(timeout_s=30)
        self.addCleanup(session.close, 1.0)
        end_later(self, session.pid)
        run_dir = os.path.join(self.root, "run")
        cap = capture.BrokerCapture(run_dir, "python.exe", session=session)
        cap.start()
        hwnd = None
        deadline = time.monotonic() + 10
        while hwnd is None and time.monotonic() < deadline:
            hwnd = broker.find_session_window(session.pid)
            time.sleep(0.05)
        self.assertTrue(hwnd, "the broker has its hidden end-of-session window")
        self.assertFalse(_user32.IsWindowVisible(hwnd), "and it is never shown")
        time.sleep(0.5)
        self.assertTrue(_user32.PostMessageW(hwnd, broker.WM_ENDSESSION, 1, 0))
        self.assertEqual(wait_exit(session.pid, 15.0), broker.EXIT_OK, self.read_log())
        record = cap.stop()
        self.assertTrue(cap.ended_by_session)
        self.assertTrue(record["session_ended"])
        self.assertEqual(record["capture_exit"], 0, record)
        self.assertEqual(record["stop_exit"], 0, record)
        self.assertEqual(record["backend"], "broker")
        complete, rows = csv_is_complete(cap.csv_path)
        self.assertTrue(complete)
        self.assertGreater(rows, 5)
        tool = fake_presentmon.FakeTool(self.state)
        self.assertEqual(tool.running(), [])
        self.assertFalse(tool.session_exists(presentmon.SESSION_NAME))
        self.assertIn("stopped at the end of the session", self.read_log())

    def test_the_session_window_answers_the_query(self):
        launch = self.launcher()
        session = capture.BrokerSession("rbench-capture.exe", launch=launch)
        session.open(timeout_s=30)
        end_later(self, session.pid)
        hwnd = broker.find_session_window(session.pid)
        _user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                                                ctypes.POINTER(ctypes.c_size_t)]
        result = ctypes.c_size_t()
        self.assertTrue(_user32.SendMessageTimeoutW(hwnd, broker.WM_QUERYENDSESSION, 0, 0, 2, 5000,
                                                    ctypes.byref(result)))
        self.assertEqual(result.value, 1, "the broker never blocks the end of the session")
        self.assertTrue(session.alive())
        session.close()
        self.assertEqual(wait_exit(session.pid, 10.0), broker.EXIT_OK)

    def test_unknown_commands_over_the_real_pipe(self):
        launch = self.launcher()
        session = capture.BrokerSession("rbench-capture.exe", launch=launch)
        hello = session.open(timeout_s=30)
        end_later(self, session.pid)
        self.assertEqual(hello["presentmon"]["version"], "2.6.1")
        self.assertEqual(session.request("delete_everything"), {"ok": False, "error": "refused", "id": 2})
        self.assertFalse(session.request("start", capture_id="a b", process_name="x.exe")["ok"])
        self.assertFalse(session.request("stop", capture_id="never-started")["ok"])
        session.close()
        self.assertEqual(launch.processes[0].wait(10), broker.EXIT_OK)

    def test_a_parent_with_another_creation_time_is_refused(self):
        log = os.path.join(self.root, "refused.log")
        code = broker.run(["--pipe", pipe.new_name(), "--parent", str(os.getpid()), "--parent-created", "12345"],
                          self.root, fake_presentmon.FakeTool(self.state), self.staging, log, check_owner=False,
                          window=False)
        self.assertEqual(code, broker.EXIT_REFUSED)
        with open(log, encoding="utf-8") as handle:
            self.assertIn("not the parent that started the broker", handle.read())

    def test_the_server_must_be_rbench_of_the_install_folder(self):
        install = os.path.join(self.root, "install")
        accepted = {}
        for name in ("rbench.exe", "rbench-cli.exe", "other.exe"):
            exe = make_install_copy(install, name)
            if exe is None:
                self.skipTest("a copy of the interpreter cannot run here")
            accepted[name] = exe
        results = {}
        for name, exe in accepted.items():
            app, status = self.run_app("hello", exe=exe, install_dir=install)
            app.wait(30)
            results[name] = status
        for name in ("rbench.exe", "rbench-cli.exe"):
            self.assertIn("hello", results[name], results[name])
            self.assertEqual(results[name]["hello"]["broker"], broker.VERSION)
            self.assertEqual(results[name]["broker_exit"], broker.EXIT_OK)
        self.assertIn("BrokerGone", results["other.exe"].get("error", ""), results["other.exe"])
        self.assertEqual(results["other.exe"]["broker_exit"], broker.EXIT_REFUSED)
        # this interpreter itself (not in the install folder) is refused as well
        app, status = self.run_app("hello", install_dir=install)
        app.wait(30)
        self.assertEqual(status["broker_exit"], broker.EXIT_REFUSED, status)
        log = self.read_log()
        self.assertIn("other.exe", log)
        self.assertIn("refused the pipe's server", log)


REAL_PRESENTMON_ENV = "RBENCH_TEST_PRESENTMON"
NOTHING_LEFT = {"session": False, "process_ids": []}


class RealPresentMon(BrokerProcessHelpers, unittest.TestCase):
    """Design 10, step 4, as far as a PC without the installer goes: the broker as a process of its own with the
    real PresentMon 2.6.1 (opt-in, because it starts PresentMon: RBENCH_TEST_PRESENTMON names the file; elevated
    test processes only). Its staging and log folders are made and checked as the installed broker's are (owner
    Administrators, protected ACL). The captured process is a copy of this interpreter under a name nothing else
    on the PC has, started by the test; it never presents, so PresentMon traces no other program and writes no
    CSV (the record says so)."""

    def setUp(self):
        exe = os.environ.get(REAL_PRESENTMON_ENV)
        if not exe or not os.path.isfile(exe):
            self.skipTest("set %s to PresentMon %s to run these tests (they start it)"
                          % (REAL_PRESENTMON_ENV, presentmon.VERSION))
        if not winutil.is_elevated():
            self.skipTest("PresentMon needs an elevated test process")
        self.exe = os.path.abspath(exe)
        self.root = tempfile.mkdtemp(prefix="rbench-test-realbroker-")
        self.addCleanup(shutil.rmtree, self.root, True)
        if " " in self.root or not self.root.isascii():
            self.skipTest("the temporary folder has a space or a non-ASCII character in its path")
        found = presentmon.leftovers(self.exe)
        if found != NOTHING_LEFT:
            self.skipTest("a capture of this PresentMon seems to be live (%r); not touching it" % (found,))
        self.state = os.path.join(self.root, "state")
        os.makedirs(self.state)
        self.staging = os.path.join(self.root, "pdata", "capture")
        self.log = os.path.join(self.root, "pdata", "logs", "broker.log")
        self.target_name = "rbench-pm-target-%s.exe" % uuid.uuid4().hex[:12]
        target_exe = make_install_copy(os.path.join(self.root, "target"), self.target_name)
        if target_exe is None:
            self.skipTest("a copy of the interpreter cannot run here")
        self.target = subprocess.Popen([target_exe, "-I", "-c", "import time; time.sleep(300)"],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(self.end_target)
        self.addCleanup(self.nothing_left_behind)     # runs before the target ends and the folder goes

    def end_target(self):
        if self.target.poll() is None:
            self.target.kill()
        self.target.wait(10)

    def nothing_left_behind(self):
        """Whatever a test did: no PresentMon of this file and no trace session of ours stays behind."""
        deadline = time.monotonic() + 10.0
        while presentmon.leftovers(self.exe) != NOTHING_LEFT and time.monotonic() < deadline:
            time.sleep(0.1)
        if presentmon.leftovers(self.exe) != NOTHING_LEFT:
            presentmon.remove_leftovers(presentmon.Tool(self.exe))
            self.fail("the test left a PresentMon or its trace session; removed")

    def open_session(self):
        launch = self.launcher(real_exe=self.exe)
        session = capture.BrokerSession("rbench-capture.exe", launch=launch)
        hello = session.open(timeout_s=30)
        end_later(self, session.pid)
        self.addCleanup(session.close, 5.0)
        return launch, session, hello

    def start_capture(self, session, name="run"):
        run_dir = os.path.join(self.root, name)
        cap = capture.BrokerCapture(run_dir, self.target_name, session=session)
        cap.set_process_id(self.target.pid)
        cap.start()
        self.assertTrue(etw.session_exists(presentmon.SESSION_NAME))
        self.assertEqual(len(presentmon.processes_with_image(self.exe)), 1)
        return cap

    def assert_clean_record(self, record):
        self.assertEqual((record["capture_exit"], record["stop_exit"]), (0, 0), record)
        self.assertEqual((record["events_lost"], record["buffers_lost"], record["realtime_buffers_lost"]),
                         (0, 0, 0), record)
        self.assertEqual(record["backend"], "broker")
        self.assertEqual(record["broker_version"], broker.VERSION)
        self.assertEqual(os.path.normcase(record["exe"]), os.path.normcase(self.exe))
        self.assertEqual(record["sha256"], presentmon.PINNED_SHA256)
        self.assertEqual(record["session"], presentmon.SESSION_NAME)
        self.assertEqual(record["process_name"], self.target_name)
        self.assertEqual(record["runner_process_id"], self.target.pid)
        self.assertEqual(record["stdout"], "Started recording.")
        self.assertEqual(record["stderr"], "")
        self.assertFalse(record["csv_exists"])                     # the target never presents
        self.assertFalse(record["ok"])
        self.assertTrue(any("no capture file" in problem for problem in record["problems"]), record["problems"])

    def test_hello_capture_release_and_cleanup(self):
        launch, session, hello = self.open_session()
        self.assertIs(hello["elevated"], True)
        self.assertEqual(hello["broker"], broker.VERSION)
        self.assertEqual(hello["presentmon"], {"version": "2.6.1", "sha256_ok": True, "signature": "valid",
                                               "detail": ""})
        self.assertIsNone(broker.untrusted_reason(self.staging))
        self.assertIsNone(broker.untrusted_reason(os.path.dirname(self.log)))
        cap = self.start_capture(session)
        self.assertEqual(os.path.normcase(os.path.dirname(cap._staging)), os.path.normcase(self.staging))
        self.assertEqual(broker.loose_access(cap._staging), [], "only SYSTEM and Administrators may change it")
        time.sleep(1.0)
        record = cap.stop()
        self.assert_clean_record(record)
        self.assertNotIn("session_ended", record)
        self.assertEqual(sorted(os.listdir(cap.run_dir)), [presentmon.STDERR_NAME, presentmon.STDOUT_NAME])
        self.assertEqual(os.listdir(self.staging), [], "the app released the staging folder")
        self.assertEqual(presentmon.leftovers(self.exe), NOTHING_LEFT)
        cleaned = session.request("cleanup")
        self.assertIs(cleaned["ok"], True, cleaned)
        self.assertEqual(cleaned["found"], {"processes": 0, "session": False})
        session.close()
        self.assertEqual(launch.processes[0].wait(15), broker.EXIT_OK)
        log = self.read_log()
        for text in ("serving", "capture %s of %s started" % (cap.capture_id, self.target_name),
                     "capture %s ended by stop" % cap.capture_id, "cleanup:", "bye", "exit 0"):
            self.assertIn(text, log)

    def test_the_end_of_the_session_stops_presentmon_in_order(self):
        launch, session, hello = self.open_session()
        cap = self.start_capture(session)
        hwnd = self.session_window(session.pid)
        self.assertTrue(hwnd, "the broker has its hidden end-of-session window")
        time.sleep(0.5)
        self.assertTrue(_user32.PostMessageW(hwnd, broker.WM_ENDSESSION, 1, 0))
        self.assertEqual(wait_exit(session.pid, 15.0), broker.EXIT_OK, self.read_log())
        record = cap.stop()
        self.assertTrue(cap.ended_by_session)
        self.assertIs(record["session_ended"], True)
        self.assert_clean_record(record)
        self.assertEqual(presentmon.leftovers(self.exe), NOTHING_LEFT)
        self.assertIn("stopped at the end of the session", self.read_log())
        # The broker had no time to be released: the next session's cleanup removes the old staging folder.
        self.assertEqual(os.listdir(self.staging), [cap.capture_id])
        launch2, session2, hello2 = self.open_session()
        cleaned = session2.request("cleanup")
        self.assertIs(cleaned["ok"], True, cleaned)
        self.assertEqual(cleaned["staging_removed"], 1)
        self.assertEqual(os.listdir(self.staging), [])

    def test_the_death_of_the_app_aborts_presentmon_and_the_broker_exits_within_5_s(self):
        app, status = self.run_app("capture", real_exe=self.exe, process_name=self.target_name,
                                   target_pid=self.target.pid)
        self.assertTrue(status.get("started"), status)
        broker_pid = status["broker_pid"]
        handle = _kernel32.OpenProcess(0x00100000 | 0x1000, False, broker_pid)
        self.assertTrue(handle)
        try:
            time.sleep(0.5)
            app.kill()                       # this test started the app child
            killed = time.monotonic()
            code = wait_exit(handle, 5.0, is_handle=True)
            took = time.monotonic() - killed
        finally:
            _kernel32.CloseHandle(handle)
        self.assertEqual(code, broker.EXIT_PARENT_GONE, self.read_log())
        self.assertLess(took, 5.0)
        self.assertEqual(presentmon.leftovers(self.exe), NOTHING_LEFT)
        log = self.read_log()
        self.assertIn("the app's process has ended", log)
        self.assertIn("aborted", log)
        sys.stderr.write("[the broker ended %.2f s after the app] " % took)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--app-child"]:
        sys.exit(app_child(sys.argv[2]))
    unittest.main()
