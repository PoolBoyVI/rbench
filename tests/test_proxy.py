# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Tests of the proxy DLL (the sources in proxy\, built by proxy\build.cmd).
#
# Run alone: python -I tests\test_proxy.py
#
# Every case runs in a child process (tests\proxy_fixtures\child.py) that loads
# the DLL by full path, because the DLL decides at load time, from the
# environment and the command line, whether it is active. Small C fixtures (a
# stand-in hook, a file that starts by itself when it is loaded, a stand-in
# "real" XInput DLL, a native timing loop, a program that imports
# xinput1_4.dll as the runners do) are built by the test.
#
# Everything this file writes goes into one scratch folder: RBENCH_TEST_SCRATCH
# when it is set, else the user's temporary folder (rbench-test-proxy). The
# proxy under test is built there too ('proxy\build.cmd /out <scratch>\proxy'),
# from the same sources and with the same switches as the DLL a checkout or a
# release uses; the repository is never written. Each kind of build is redone
# when its sources are newer. Cases that need the compiler are skipped when
# Visual Studio 2022 with the C++ x64 tools is not installed.

import ctypes
import functools
import json
import re
import shutil
import struct
import subprocess
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROXY_DIR = os.path.join(REPO, "proxy")
FIXTURE_DIR = os.path.join(REPO, "tests", "proxy_fixtures")
CHILD = os.path.join(FIXTURE_DIR, "child.py")

ERROR_SUCCESS = 0
ERROR_BAD_ARGUMENTS = 160
ERROR_DEVICE_NOT_CONNECTED = 1167

BUTTON_START = 0x0010
BUTTON_GUIDE = 0x0400
BUTTON_A = 0x1000
BUTTON_B = 0x2000
BUTTON_X = 0x4000

# A key must be down this soon after its line was appended (the task's figure).
DOWN_WITHIN_MS = 50.0
# How far a measured hold or delay may be from the asked one. The proxy is
# exact to about a millisecond; the rest is for a busy PC.
TIMING_SLACK_MS = 40.0
# A case whose figures depend on the PC's scheduling runs up to this many times
# (timing_tolerant): a busy PC (the whole suite at once, a game in the
# background) can stall the child or the proxy's worker thread for tens of
# milliseconds, and a later attempt does not meet the same stall. A real fault
# fails every attempt; every repeat is reported at the end.
TIMING_ATTEMPTS = 5

ACTIVE = ("run", "--execute")
CREATE_NO_WINDOW = 0x08000000

REPORT = []


def system_directory():
    buffer = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(buffer, 260)
    return buffer.value


SYSTEM_DLL = os.path.join(system_directory(), "xinput1_4.dll")


def system_controller_present():
    """Whether a real XInput controller answers on index 0 of this PC right now."""
    state = (ctypes.c_ubyte * 16)()
    return ctypes.WinDLL(SYSTEM_DLL).XInputGetState(0, state) == ERROR_SUCCESS


def scratch_root():
    """The folder for everything this file writes: RBENCH_TEST_SCRATCH, else the temporary folder."""
    path = os.environ.get("RBENCH_TEST_SCRATCH") or os.path.join(tempfile.gettempdir(), "rbench-test-proxy")
    path = os.path.join(os.path.abspath(path), "test-proxy")
    os.makedirs(path, exist_ok=True)
    return path


SCRATCH = scratch_root()
# The proxy under test: the normal build, made into the scratch folder (never proxy\build of the repository).
PROXY_DLL = os.path.join(SCRATCH, "proxy", "xinput1_4.dll")
# The cases of this run get a folder of their own: two runs of this file at the same time (or one that failed
# and left its folders behind) must not share keys files and logs. The built fixtures above stay shared: they
# are rebuilt only when their sources are newer.
CASES = tempfile.mkdtemp(prefix="cases-", dir=SCRATCH)


# ---- reading PE files ----

def pe_tables(path):
    """Exports as [(ordinal, name or None, forwarder or None)], imported DLL names, machine."""
    with open(path, "rb") as file:
        data = file.read()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("not a PE file: " + path)
    machine, section_count = struct.unpack_from("<HH", data, pe + 4)
    optional_size = struct.unpack_from("<H", data, pe + 20)[0]
    optional = pe + 24
    magic = struct.unpack_from("<H", data, optional)[0]
    directories = optional + (112 if magic == 0x20B else 96)
    export_rva, export_size = struct.unpack_from("<II", data, directories)
    import_rva = struct.unpack_from("<I", data, directories + 8)[0]
    sections = []
    for index in range(section_count):
        virtual_size, virtual_address, raw_size, raw_offset = struct.unpack_from(
            "<IIII", data, optional + optional_size + 40 * index + 8)
        sections.append((virtual_address, max(virtual_size, raw_size), raw_offset))

    def offset(rva):
        for virtual_address, size, raw_offset in sections:
            if virtual_address <= rva < virtual_address + size:
                return rva - virtual_address + raw_offset
        raise ValueError("address outside the sections: %#x" % rva)

    def text(rva):
        start = offset(rva)
        return data[start:data.index(b"\0", start)].decode("ascii")

    exports = []
    if export_rva:
        base, function_count, name_count, functions, names, ordinals = struct.unpack_from(
            "<IIIIII", data, offset(export_rva) + 16)
        named = {}
        for index in range(name_count):
            name_rva = struct.unpack_from("<I", data, offset(names) + 4 * index)[0]
            slot = struct.unpack_from("<H", data, offset(ordinals) + 2 * index)[0]
            named[slot] = text(name_rva)
        for slot in range(function_count):
            rva = struct.unpack_from("<I", data, offset(functions) + 4 * slot)[0]
            if rva == 0:
                continue
            forwarder = text(rva) if export_rva <= rva < export_rva + export_size else None
            exports.append((base + slot, named.get(slot), forwarder))
    imports = []
    if import_rva:
        at = offset(import_rva)
        while True:
            name_rva = struct.unpack_from("<I", data, at + 12)[0]
            if name_rva == 0:
                break
            imports.append(text(name_rva))
            at += 20
    return {"exports": exports, "imports": imports, "machine": machine}


# ---- building ----

class ToolsMissing(Exception):
    pass


def run_script(script, *arguments):
    """Runs a .cmd file. With /s and one more pair of quotes around everything, cmd.exe keeps the inner quotes."""
    inner = " ".join('"%s"' % part for part in (script,) + arguments)
    done = subprocess.run('cmd.exe /d /s /c "%s"' % inner, capture_output=True, text=True,
                          encoding="mbcs", errors="replace", creationflags=CREATE_NO_WINDOW)
    output = done.stdout + done.stderr
    if done.returncode != 0:
        if "no Visual Studio " in output:             # vcenv.cmd found no compiler: skip, not fail
            raise ToolsMissing(output.strip())
        raise RuntimeError("%s failed (exit code %d):\n%s" % (script, done.returncode, output))
    return output


def newest(folder, extensions):
    return max(os.path.getmtime(os.path.join(folder, name)) for name in os.listdir(folder)
               if os.path.splitext(name)[1].lower() in extensions)


def is_fresh(outputs, source_time):
    return all(os.path.exists(path) and os.path.getmtime(path) >= source_time for path in outputs)


# What the proxy's build depends on: its sources and scripts, and the version it takes from rbench\__init__.py.
PROXY_SOURCES = (".c", ".h", ".def", ".rc", ".cmd")
VERSION_FILE = os.path.join(REPO, "rbench", "__init__.py")


def proxy_sources_time():
    return max(newest(PROXY_DIR, PROXY_SOURCES), os.path.getmtime(VERSION_FILE))


def release_version():
    with open(VERSION_FILE, encoding="utf-8") as file:
        return re.search(r'^__version__\s*=\s*"([^"]+)"', file.read(), re.M).group(1)


_proxy = None


def ensure_proxy():
    """Builds the proxy under test into the scratch folder when it is missing or older than its sources."""
    global _proxy
    if _proxy is None:
        try:
            if not is_fresh([PROXY_DLL], proxy_sources_time()):
                run_script(os.path.join(PROXY_DIR, "build.cmd"), "/out", os.path.dirname(PROXY_DLL))
            _proxy = PROXY_DLL
        except ToolsMissing as missing:
            _proxy = missing
    if isinstance(_proxy, ToolsMissing):
        raise unittest.SkipTest("needs the C compiler to build the proxy: %s" % _proxy)
    return _proxy


_fixtures = None
_test_build = None


def fixtures():
    """Paths of the built C fixtures; skips the calling test when there is no compiler."""
    global _fixtures
    if _fixtures is None:
        folder = os.path.join(SCRATCH, "fixtures")
        paths = {
            "hook": os.path.join(folder, "hook_dummy.dll"),
            "selfstart": os.path.join(folder, "selfstart_dummy.dll"),
            "fake": os.path.join(folder, "fake_xinput.dll"),
            "bench": os.path.join(folder, "bench_helper.dll"),
            "host": os.path.join(folder, "host_sim.exe"),
        }
        try:
            if not is_fresh(paths.values(), newest(FIXTURE_DIR, (".c", ".def", ".cmd"))):
                run_script(os.path.join(FIXTURE_DIR, "build.cmd"), folder)
            _fixtures = paths
        except ToolsMissing as missing:
            _fixtures = missing
    if isinstance(_fixtures, ToolsMissing):
        raise unittest.SkipTest("needs the C compiler: %s" % _fixtures)
    return _fixtures


def proxy_test_build():
    """The proxy built with RBENCH_PROXY_TEST: it forwards to the DLL named by RBENCH_TEST_REAL_DLL."""
    global _test_build
    if _test_build is None:
        folder = os.path.join(SCRATCH, "testbuild")
        path = os.path.join(folder, "xinput1_4.dll")
        try:
            if not is_fresh([path], proxy_sources_time()):
                run_script(os.path.join(PROXY_DIR, "build.cmd"), "/test", "/out", folder)
            _test_build = path
        except ToolsMissing as missing:
            _test_build = missing
    if isinstance(_test_build, ToolsMissing):
        raise unittest.SkipTest("needs the C compiler: %s" % _test_build)
    return _test_build


def setUpModule():
    ensure_proxy()


def tearDownModule():
    if REPORT:
        sys.stderr.write("\n" + "\n".join(REPORT) + "\n")
    shutil.rmtree(CASES, ignore_errors=True)


# ---- running a case ----

LOG_LINE = re.compile(r"^(\d+) (.+)$")


class ProxyCase(unittest.TestCase):
    """One folder per test, with the keys file and the proxy log of its child processes in it."""

    def setUp(self):
        self.folder = os.path.join(CASES, ".".join(self.id().split(".")[-2:]))
        shutil.rmtree(self.folder, ignore_errors=True)
        os.makedirs(self.folder)
        self.keys = os.path.join(self.folder, "keys.txt")
        self.log = os.path.join(self.folder, "proxy.log")

    def environment(self, proxy="1", keys=True, log=True, extra=None):
        """The child's environment: ours without any RBENCH_ variable, plus the case's."""
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("RBENCH_")}
        if proxy is not None:
            env["RBENCH_PROXY"] = proxy
        if keys:
            env["RBENCH_KEYS_FILE"] = self.keys
        if log:
            env["RBENCH_PROXY_LOG"] = self.log
        env.update(extra or {})
        return env

    def child(self, steps, arguments=ACTIVE, dll=None, env=None, plan=None):
        content = {"dll": dll or PROXY_DLL, "system": SYSTEM_DLL, "keys": self.keys, "log": self.log, "steps": steps}
        content.update(plan or {})
        plan_path = os.path.join(self.folder, "plan.json")
        with open(plan_path, "w", encoding="utf-8") as file:
            json.dump(content, file)
        done = subprocess.run([sys.executable, "-I", CHILD, plan_path] + list(arguments),
                              env=self.environment() if env is None else env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180, creationflags=CREATE_NO_WINDOW)
        if done.returncode != 0:
            self.fail("the child process ended with exit code %d (%#x):\n%s"
                      % (done.returncode, done.returncode & 0xFFFFFFFF, done.stderr))
        return json.loads(done.stdout)

    def log_lines(self):
        """The proxy log as [(stamp, text)]; every line must start with a counter value."""
        with open(self.log, "rb") as file:
            raw = file.read()
        self.assertTrue(raw.endswith(b"\n"), "the log ends inside a line")
        lines = []
        for line in raw.decode("utf-8").split("\n")[:-1]:
            match = LOG_LINE.match(line)
            self.assertIsNotNone(match, "log line without a stamp: %r" % line)
            lines.append((int(match.group(1)), match.group(2)))
        return lines

    def log_text(self):
        return "\n".join(text for _, text in self.log_lines())

    def assert_in_log(self, wanted):
        text = self.log_text()
        self.assertIn(wanted, text, "the proxy log is:\n" + text)

    def hook_lines(self):
        return [text for _, text in self.log_lines() if text.startswith("hook: ")]

    def assert_started_by_itself(self, marker, program_thread):
        """The marker of selfstart_dummy.dll: loaded on a thread that is not the program's (the proxy's worker
        thread loads it), then running on the thread the file started for itself."""
        with open(marker, encoding="ascii") as file:
            marks = file.read().splitlines()
        self.assertEqual([mark.split(" ")[0] for mark in marks], ["loaded", "running"], marks)
        loaded, running = [int(mark.partition("thread=")[2]) for mark in marks]
        self.assertNotEqual(loaded, program_thread, "the file must not be loaded on the program's own thread")
        self.assertNotIn(running, (loaded, program_thread), "the file's own thread did not run")

    def assert_close(self, measured, wanted, slack=TIMING_SLACK_MS, what="time"):
        self.assertLessEqual(abs(measured - wanted), slack,
                             "%s: measured %.1f ms, wanted %.1f ms (+- %.0f)" % (what, measured, wanted, slack))

    def down_after(self, out, append_index, watch_index):
        """Milliseconds from an append to the press it caused (the watch's second state). The watch saw the press
        when it first looked after it; when that is more than DOWN_WITHIN_MS (a busy PC: the child began to watch
        late), the proxy log's stamp of the press (the same counter) tells when it really began, if there is a log."""
        append = out["results"][append_index]
        seen = out["results"][watch_index][1]["ms"] - append["ms"]
        if seen <= DOWN_WITHIN_MS or not os.path.isfile(self.log):
            return seen
        downs = [stamp for stamp, text in self.log_lines() if text.startswith("keys: down ") and stamp >= append["qpc"]]
        if not downs:
            return seen
        return min(seen, (downs[0] - append["qpc"]) * 1000.0 / out["qpc_hz"])

    def assert_changes(self, changes):
        """A watch result: every entry differs from the one before in state and has the next packet number."""
        for before, after in zip(changes, changes[1:]):
            self.assertEqual(after["rc"], ERROR_SUCCESS)
            self.assertNotEqual((before["buttons"], before["right_x"], before["right_y"]),
                                (after["buttons"], after["right_x"], after["right_y"]),
                                "the packet number changed and the state did not: %r" % (changes,))
            self.assertEqual(after["packet"], (before["packet"] + 1) & 0xFFFFFFFF,
                             "a state change must raise the packet number by one: %r" % (changes,))

    def assert_same_as_system(self, rows, note=""):
        self.assertGreater(len(rows), 30)
        for label, proxy, system in rows:
            self.assertEqual(proxy, system, label + note)


# Waits until the worker thread follows the keys file.
FOLLOWING = ["wait_log", "keys: following", 15]


def timing_sensitive(test):
    """The test, run again (with a fresh case folder) when one of its checks fails, up to TIMING_ATTEMPTS times."""
    @functools.wraps(test)
    def run(self):
        for attempt in range(1, TIMING_ATTEMPTS + 1):
            try:
                return test(self)
            except self.failureException as failure:
                if attempt == TIMING_ATTEMPTS:
                    raise
                first = (str(failure).splitlines() or [""])[0][:160]
                REPORT.append("%s: attempt %d of %d failed (%s); running it again"
                              % (self.id(), attempt, TIMING_ATTEMPTS, first))
                self.setUp()
    return run


def timing_tolerant(cls):
    """Every test of cls runs as timing_sensitive."""
    for name, value in list(vars(cls).items()):
        if name.startswith("test_") and callable(value):
            setattr(cls, name, timing_sensitive(value))
    return cls


# ---- the cases ----

class TimingTolerance(unittest.TestCase):
    """timing_sensitive itself: a passing attempt ends the repeats, a real fault fails every one, a skip is no fault."""

    def test_repeats_until_an_attempt_passes_and_reports_each(self):
        calls, setups = [], []

        class Case(unittest.TestCase):
            def setUp(self):
                setups.append(1)

            def runTest(self):
                calls.append(1)
                self.assertGreaterEqual(len(calls), TIMING_ATTEMPTS, "a stall")

        before = len(REPORT)
        case = Case()
        timing_sensitive(Case.runTest)(case)
        reported, REPORT[before:] = REPORT[before:], []
        self.assertEqual(len(calls), TIMING_ATTEMPTS)
        self.assertEqual(len(setups), TIMING_ATTEMPTS - 1)          # a fresh setUp before every repeat
        self.assertEqual(len(reported), TIMING_ATTEMPTS - 1)
        self.assertIn("a stall", reported[0])

    def test_a_fault_of_every_attempt_fails_and_a_skip_is_not_repeated(self):
        calls = []

        class Case(unittest.TestCase):
            def always(self):
                calls.append("fail")
                self.fail("always")

            def skipped(self):
                calls.append("skip")
                self.skipTest("no compiler")

        before = len(REPORT)
        with self.assertRaises(AssertionError):
            timing_sensitive(Case.always)(Case("always"))
        self.assertEqual(calls.count("fail"), TIMING_ATTEMPTS)
        with self.assertRaises(unittest.SkipTest):
            timing_sensitive(Case.skipped)(Case("skipped"))
        self.assertEqual(calls.count("skip"), 1)
        del REPORT[before:]


class ExportTable(unittest.TestCase):

    def test_exports_equal_the_system_dll(self):
        ours = pe_tables(PROXY_DLL)
        system = pe_tables(SYSTEM_DLL)
        self.assertEqual([(ordinal, name) for ordinal, name, _ in ours["exports"]],
                         [(ordinal, name) for ordinal, name, _ in system["exports"]])
        self.assertTrue(any(name is None for _, name, _ in ours["exports"]), "the exports without a name are missing")
        self.assertEqual([entry for entry in ours["exports"] if entry[2] is not None], [],
                         "exports must be functions of the proxy, not forwarder strings")

    def test_x64_and_only_kernel32(self):
        ours = pe_tables(PROXY_DLL)
        self.assertEqual(ours["machine"], 0x8664)
        self.assertEqual([name.upper() for name in ours["imports"]], ["KERNEL32.DLL"])


class Inert(ProxyCase):

    def test_forwards_and_writes_nothing_without_rbench_proxy(self):
        # Everything else that could make it act is there: the arguments, a keys file, a log name.
        with open(self.keys, "wb") as file:
            file.write(b"Enter 5.000 0.000\n")
        out = self.child([["compare_system"], ["sleep", 0.3], ["compare_system"]], env=self.environment(proxy=None))
        self.assert_same_as_system(out["results"][0])
        self.assert_same_as_system(out["results"][2])
        self.assertFalse(os.path.exists(self.log), "an inert proxy must not write a log")

    def test_inert_with_a_hook_named(self):
        marker = os.path.join(self.folder, "marker.txt")
        env = self.environment(proxy=None, extra={"RBENCH_HOOK_DLL": fixtures()["hook"], "RBENCH_TEST_MARKER": marker})
        self.child([["sample"], ["sleep", 0.3]], env=env)
        self.assertFalse(os.path.exists(marker), "an inert proxy must not start the hook")
        self.assertFalse(os.path.exists(self.log))

    def test_not_active_without_run_and_execute(self):
        with open(self.keys, "wb") as file:
            file.write(b"Enter 5.000 0.000\n")
        for arguments in ([], ["run"], ["--execute"], ["running", "--execute"], ["run", "--executes"],
                          ["RUN", "--EXECUTE"], ["run --execute"], ["x\\run", "--execute"]):
            out = self.child([["compare_system"], ["sleep", 0.2]], arguments=arguments)
            self.assert_same_as_system(out["results"][0], " with arguments %r" % (arguments,))
            self.assertFalse(os.path.exists(self.log), "active with arguments %r" % (arguments,))

    def test_not_active_unless_rbench_proxy_is_1(self):
        for value in ("0", "", "true", "11", " 1"):
            out = self.child([["compare_system"], ["sleep", 0.2]], env=self.environment(proxy=value))
            self.assert_same_as_system(out["results"][0], " with RBENCH_PROXY=%r" % (value,))
            self.assertFalse(os.path.exists(self.log), "active with RBENCH_PROXY=%r" % (value,))

    def test_active_with_the_arguments_in_any_place(self):
        # As the runners are started: <exe> run <game exe> --execute --console series-x
        for arguments in (["run", "C:\\some folder\\game.exe", "--execute", "--console", "series-x"],
                          ["--execute", "a \"quoted\" word", "run"]):
            if os.path.exists(self.log):
                os.remove(self.log)
            out = self.child([["wait_log", "proxy active", 15]], arguments=arguments, env=self.environment(keys=False))
            self.assertTrue(out["results"][0], "not active with arguments %r" % (arguments,))
            self.assert_in_log("proxy active: pid=")


class ActiveWithoutKeys(ProxyCase):

    def test_forwards_and_logs(self):
        out = self.child([["thread_id"], ["compare_system"], ["wait_log", "real: loaded", 15]],
                         env=self.environment(keys=False))
        self.assert_same_as_system(out["results"][1])
        lines = self.log_lines()
        header = lines[0][1]
        self.assertTrue(header.startswith("proxy active: pid=%d exe=" % out["pid"]), header)
        self.assertIn(" exe=" + out["exe"].lower() + " dll=" + PROXY_DLL.lower() + " build=", header.lower())
        # The release's version, not a date: the build is reproducible.
        self.assertIn(' build="%s" ' % release_version(), header)
        self.assertIn(" qpc_hz=%d " % out["qpc_hz"], header)
        self.assertTrue(header.endswith("virtual_controller=0"), header)
        self.assertNotIn("TEST-BUILD", header)
        for stamp, text in lines:
            self.assertTrue(out["begin_qpc"] <= stamp <= out["end_qpc"] + 5 * out["qpc_hz"],
                            "not a counter value of this process's lifetime: %d %s" % (stamp, text))
        text = self.log_text()
        self.assertIn("real: loaded " + SYSTEM_DLL.lower(), text.lower())
        self.assertIn("hook: RBENCH_HOOK_DLL is not set", text)
        # One line per function at its first call, with the calling thread.
        thread = out["results"][0]
        for name in ("XInputGetState", "XInputSetState", "XInputGetCapabilities", "XInputEnable",
                     "XInputGetBatteryInformation", "XInputGetKeystroke", "XInputGetAudioDeviceIds",
                     "ordinal 100 (get state with the guide button)", "ordinal 102", "ordinal 104",
                     "ordinal 108", "ordinal 109"):
            wanted = "xinput: first call of %s on thread %d\n" % (name, thread)
            self.assertEqual((text + "\n").count(wanted), 1, wanted + text)
        self.assertNotIn("first call of ordinal 101", text)
        self.assertNotIn("keys:", text)
        self.assertEqual(lines[-1][1], "detach: process exit")


@timing_tolerant
class Keys(ProxyCase):

    def test_enter_is_button_a_for_the_hold(self):
        out = self.child([FOLLOWING, ["sample"], ["append", "Enter 0.200 0.000\n"], ["watch", 0.6]])
        rest, append, changes = out["results"][1], out["results"][2], out["results"][3]
        self.assertEqual((rest["rc"], rest["buttons"], rest["right_x"], rest["right_y"]), (ERROR_SUCCESS, 0, 0, 0))
        self.assert_changes(changes)
        self.assertEqual([change["buttons"] for change in changes], [0, BUTTON_A, 0], changes)
        self.assertEqual(changes[0]["packet"], rest["packet"])
        down, up = changes[1], changes[2]
        self.assertLessEqual(self.down_after(out, 2, 3), DOWN_WITHIN_MS, "button A came late")
        self.assert_close(up["ms"] - down["ms"], 200.0, what="hold of Enter")
        # The log tells the same with the raw counter: the line, the key down, the key up.
        lines = self.log_lines()
        stamps = {text: stamp for stamp, text in lines}
        line = 'keys: line 1 "Enter 0.200 0.000": button A, hold 0.200 s, delay 0.000 s'
        self.assertIn(line, stamps)
        up_line = [text for _, text in lines if text.startswith("keys: up Enter (line 1), seen by ")]
        self.assertEqual(len(up_line), 1, lines)
        went_down, went_up = stamps["keys: down Enter (line 1)"], stamps[up_line[0]]
        # The watch loop polled all the time the key was down, and the log says so.
        self.assertGreater(int(re.search(r"seen by (\d+) get-state calls$", up_line[0]).group(1)), 1000)
        to_ms = 1000.0 / out["qpc_hz"]
        self.assertLessEqual(stamps[line], went_down)
        self.assertLessEqual((went_down - append["qpc"]) * to_ms, DOWN_WITHIN_MS)
        self.assertLessEqual(went_down, down["qpc"])
        self.assert_close((went_up - went_down) * to_ms, 200.0, slack=15.0, what="hold in the log")
        self.assertTrue(lines[-1][1].startswith("detach: process exit; get-state calls for index 0: "), lines[-1][1])
        self.assertTrue(lines[-1][1].endswith("key lines played: 1, skipped: 0"), lines[-1][1])

    def test_j_then_l_is_left_then_right_then_centre(self):
        out = self.child([FOLLOWING, ["append", "J 0.150 0.000\nL 0.150 0.150\n"], ["watch", 0.6]])
        append, changes = out["results"][1], out["results"][2]
        self.assert_changes(changes)
        self.assertEqual([(change["right_x"], change["right_y"], change["buttons"]) for change in changes],
                         [(0, 0, 0), (-32768, 0, 0), (32767, 0, 0), (0, 0, 0)], changes)
        self.assertLessEqual(self.down_after(out, 1, 2), DOWN_WITHIN_MS)
        self.assert_close(changes[2]["ms"] - changes[1]["ms"], 150.0, what="time looking left")
        self.assert_close(changes[3]["ms"] - changes[2]["ms"], 150.0, what="time looking right")

    def test_i_and_k_are_up_and_down(self):
        out = self.child([FOLLOWING, ["append", "I 0.100\n"], ["watch", 0.3], ["append", "K 0.100\n"], ["watch", 0.3]])
        self.assertEqual([change["right_y"] for change in out["results"][2]], [0, 32767, 0])
        self.assertEqual([change["right_y"] for change in out["results"][4]], [0, -32768, 0])
        self.assertEqual([change["right_x"] for change in out["results"][2] + out["results"][4]], [0] * 6)

    def test_delay_is_honoured(self):
        out = self.child([FOLLOWING, ["append", "Enter 0.100 0.300\n"], ["watch", 0.7]])
        append, changes = out["results"][1], out["results"][2]
        self.assert_changes(changes)
        self.assertEqual([change["buttons"] for change in changes], [0, BUTTON_A, 0], changes)
        self.assertGreaterEqual(changes[1]["ms"] - append["ms"], 299.0, "the key went down before its delay")
        self.assert_close(changes[1]["ms"] - append["ms"], 300.0, what="delay")
        self.assert_close(changes[2]["ms"] - changes[1]["ms"], 100.0, what="hold")

    def test_defaults_are_150_ms_and_no_delay(self):
        out = self.child([FOLLOWING, ["append", "Esc\n"], ["watch", 0.4], ["append", "backspace 0.1\n"], ["watch", 0.4]])
        first, second = out["results"][2], out["results"][4]
        self.assertEqual([change["buttons"] for change in first], [0, BUTTON_START, 0], first)
        self.assertLessEqual(self.down_after(out, 1, 2), DOWN_WITHIN_MS)
        self.assert_close(first[2]["ms"] - first[1]["ms"], 150.0, what="default hold")
        self.assertEqual([change["buttons"] for change in second], [0, BUTTON_B, 0], second)
        self.assert_close(second[2]["ms"] - second[1]["ms"], 100.0, what="hold of a key named in lower case")
        self.assert_in_log('keys: line 1 "Esc": button START, hold 0.150 s, delay 0.000 s')

    def test_unknown_lines_are_skipped_and_logged(self):
        bad = ["Bogus 1 2", "Enter 0.1 0.1 0.1", "Enter abc", "Enter 0", "Enter -1", "Enter 0.1 x", "Space", "Enter 99999"]
        out = self.child([FOLLOWING, ["append", "\n".join(bad) + "\n\n   \nEnter 0.100\n"], ["watch", 0.4]])
        append, changes = out["results"][1], out["results"][2]
        self.assertEqual([change["buttons"] for change in changes], [0, BUTTON_A, 0], changes)
        self.assertLessEqual(self.down_after(out, 1, 2), DOWN_WITHIN_MS)
        text = self.log_text()
        for number, line in enumerate(bad, 1):
            self.assertRegex(text, r'keys: line %d "%s": not a key line[^\n]*, skipped' % (number, re.escape(line)))
        self.assertIn('keys: line 9 "Enter 0.100": button A', text)
        self.assertIn("key lines played: 1, skipped: 8", text)

    def test_windows_line_ends_and_a_line_written_in_two_parts(self):
        out = self.child([
            FOLLOWING,
            ["append", "Esc 0.100 0.000\r\n"], ["watch", 0.3],
            ["append", "Back"], ["watch", 0.25],
            ["append", "space 0.100 0.000\r\n"], ["watch", 0.3],
        ])
        results = out["results"]
        self.assertEqual([change["buttons"] for change in results[2]], [0, BUTTON_START, 0], results[2])
        self.assertEqual([change["buttons"] for change in results[4]], [0], "half a line must not press anything")
        self.assertEqual([change["buttons"] for change in results[6]], [0, BUTTON_B, 0], results[6])
        self.assertLessEqual(self.down_after(out, 5, 6), DOWN_WITHIN_MS)
        self.assert_in_log("key lines played: 2, skipped: 0")

    def test_more_than_one_key_down_at_a_time(self):
        lines = "Enter 0.300 0.000\nBackspace 0.100 0.100\nI 0.100 0.150\nJ 0.300 0.000\nL 0.100 0.050\n"
        out = self.child([FOLLOWING, ["append", lines], ["watch", 0.6]])
        changes = out["results"][2]
        self.assert_changes(changes)
        states = [(change["buttons"], change["right_x"], change["right_y"]) for change in changes]
        self.assertEqual(states, [
            (0, 0, 0),
            (BUTTON_A, -32768, 0),                  # 0 ms: Enter and J
            (BUTTON_A, 0, 0),                       # 50 ms: L as well; left and right cancel
            (BUTTON_A | BUTTON_B, 0, 0),            # 100 ms: Backspace
            (BUTTON_A | BUTTON_B, -32768, 32767),   # 150 ms: L up, I down
            (BUTTON_A, -32768, 32767),              # 200 ms: Backspace up
            (BUTTON_A, -32768, 0),                  # 250 ms: I up
            (0, 0, 0),                              # 300 ms: Enter and J up
        ], changes)

    def test_keys_file_that_appears_later(self):
        out = self.child([FOLLOWING, ["wait_log", "keys: waiting for the file", 15], ["sample"], ["sleep", 0.3],
                          ["append", "Enter 0.100\n"], ["watch", 0.3]])
        self.assertEqual(out["results"][2]["rc"], ERROR_SUCCESS, "the virtual controller is there before its file")
        changes = out["results"][5]
        self.assertEqual([change["buttons"] for change in changes], [0, BUTTON_A, 0], changes)
        self.assertLessEqual(self.down_after(out, 4, 5), DOWN_WITHIN_MS)
        self.assert_in_log("keys: file opened")

    def test_lines_already_in_the_file_are_played(self):
        with open(self.keys, "wb") as file:
            file.write(b"\xef\xbb\xbfEnter 0.300\n")       # with a byte order mark, as some editors write
        out = self.child([["watch", 1.0]])
        self.assertEqual([change["buttons"] for change in out["results"][0]], [0, BUTTON_A, 0], out["results"][0])
        self.assert_in_log('keys: line 1 "Enter 0.300": button A')

    def test_truncated_rewritten_replaced_and_deleted_file(self):
        out = self.child([
            FOLLOWING,
            ["append", "Enter 0.050\nEnter 0.050 0.100\n"], ["watch", 0.4],
            ["write", "Esc 0.050\n"], ["watch", 0.4],                               # shorter
            ["write", "Backspace 0.050\nBackspace 0.050 0.100\n"], ["watch", 0.4],  # longer, written anew
            ["replace", "J 0.050\n"], ["watch", 0.7],                               # another file under the name
            ["delete"], ["sleep", 0.1], ["append", "L 0.050\n"], ["watch", 0.7],
        ])
        results = out["results"]
        self.assertEqual([change["buttons"] for change in results[2]], [0, BUTTON_A, 0, BUTTON_A, 0], results[2])
        self.assertEqual([change["buttons"] for change in results[4]], [0, BUTTON_START, 0], results[4])
        self.assertEqual([change["buttons"] for change in results[6]], [0, BUTTON_B, 0, BUTTON_B, 0], results[6])
        self.assertEqual([change["right_x"] for change in results[8]], [0, -32768, 0], results[8])
        self.assertEqual([change["right_x"] for change in results[12]], [0, 32767, 0], results[12])
        text = self.log_text()
        self.assertIn("keys: the file got shorter, reading it from the start", text)
        self.assertIn("keys: the file was rewritten, reading it from the start", text)
        self.assertRegex(text, "keys: the file was (replaced|deleted)")
        self.assertIn("key lines played: 7, skipped: 0", text)

    def test_a_watch_that_begins_late_opens_with_the_state_before_the_write(self):
        # The child stands in for a busy PC: it begins to watch 0.1 s after the append, when the key is long down.
        out = self.child([FOLLOWING, ["append", "Enter 0.300\n"], ["watch", 0.6, "plain", 0.1]])
        append, changes = out["results"][1], out["results"][2]
        self.assert_changes(changes)
        self.assertEqual([change["buttons"] for change in changes], [0, BUTTON_A, 0], changes)
        self.assertLessEqual(changes[0]["qpc"], append["qpc"], "the first state is the one from before the write")
        self.assertGreaterEqual(changes[1]["ms"] - append["ms"], 99.0, "the press is seen when the watch begins")
        self.assert_in_log('keys: line 1 "Enter 0.300": button A')

    def test_line_too_long_and_too_many_presses(self):
        out = self.child([
            FOLLOWING,
            ["append", "x" * 10000 + "\nEnter 0.100\n"], ["watch", 0.3],
            ["append", "Backspace 0.050 0.200\n" * 40], ["watch", 0.5],
        ])
        results = out["results"]
        # A watch after a write opens with the state from just before the write (child.py), also when the child
        # began to watch only after the press began (a busy PC).
        self.assertEqual([change["buttons"] for change in results[2]], [0, BUTTON_A, 0], results[2])
        # The 32 presses that were taken overlap into one.
        self.assertEqual([change["buttons"] for change in results[4]], [0, BUTTON_B, 0], results[4])
        text = self.log_text()
        self.assertIn("keys: a line is too long to be a key line, skipped", text)
        self.assertEqual(text.count("dropped: too many presses are waiting, skipped"), 8)
        self.assertIn("key lines played: 33, skipped: 9", text)

    def test_works_without_a_log_and_with_a_log_that_cannot_be_written(self):
        steps = [["sleep", 0.3], ["append", "Enter 0.100\n"], ["watch", 0.4]]
        nowhere = os.path.join(self.folder, "no", "such", "folder", "proxy.log")
        for env in (self.environment(log=False), self.environment(log=False, extra={"RBENCH_PROXY_LOG": nowhere}),
                    self.environment(log=False, extra={"RBENCH_PROXY_LOG": self.folder})):
            if os.path.exists(self.keys):
                os.remove(self.keys)
            out = self.child(steps, env=env)
            changes = out["results"][2]
            self.assertEqual([change["buttons"] for change in changes], [0, BUTTON_A, 0], changes)
        self.assertFalse(os.path.exists(self.log))

    def test_other_indices_and_functions_are_left_alone(self):
        out = self.child([FOLLOWING, ["compare_system"], ["caps", 0], ["caps", 2], ["set_state", 1000, 2000],
                          ["sample_ex"], ["other_calls"]])
        results = out["results"]
        # Index 0 is the virtual controller's for get-state, its variant, capabilities and vibration;
        # every other call must give the system DLL's own answer.
        ours = {"XInputGetState(0)", "ordinal 100 (0)", "XInputGetCapabilities(0, 0)", "XInputGetCapabilities(0, 1)",
                "XInputSetState(0)"}
        seen = set()
        for label, proxy, system in results[1]:
            if label in ours:
                seen.add(label)
            else:
                self.assertEqual(proxy, system, label)
        self.assertEqual(seen, ours)
        self.assertEqual(results[5]["rc"], ERROR_SUCCESS)
        self.assertEqual(results[6]["state_null"], ERROR_BAD_ARGUMENTS)
        self.assertEqual(results[6]["caps_null"], ERROR_BAD_ARGUMENTS)
        self.assertEqual(results[6]["set_state_null"], ERROR_BAD_ARGUMENTS)
        self.assertEqual(results[3]["rc"], ERROR_BAD_ARGUMENTS)
        if not system_controller_present():
            caps = results[2]
            self.assertEqual((caps["rc"], caps["type"], caps["sub_type"]), (ERROR_SUCCESS, 1, 1))
            self.assertEqual(caps["buttons"] & (BUTTON_A | BUTTON_B | BUTTON_START), BUTTON_A | BUTTON_B | BUTTON_START)
            self.assertNotEqual((caps["right_x"], caps["right_y"]), (0, 0))
            self.assertEqual(results[4], ERROR_SUCCESS, "vibration for the virtual controller is accepted")


@timing_tolerant
class Hook(ProxyCase):

    def setUp(self):
        super().setUp()
        self.marker = os.path.join(self.folder, "marker.txt")

    def hook_env(self, dll, entry=None, keys=True):
        extra = {"RBENCH_HOOK_DLL": dll, "RBENCH_TEST_MARKER": self.marker}
        if entry:
            extra["RBENCH_HOOK_ENTRY"] = entry
        return self.environment(keys=keys, extra=extra)

    def marker_lines(self):
        with open(self.marker, encoding="ascii") as file:
            return file.read().splitlines()

    def assert_keys_still_work(self, out, append_index, watch_index):
        changes = out["results"][watch_index]
        self.assertEqual([change["buttons"] for change in changes], [0, BUTTON_A, 0], changes)
        self.assertLessEqual(self.down_after(out, append_index, watch_index), DOWN_WITHIN_MS)

    def test_hook_is_loaded_and_started_on_the_worker_thread(self):
        hook = fixtures()["hook"]
        out = self.child([["thread_id"], ["wait_log", "hook: shvi_core_start returned", 15]],
                         env=self.hook_env(hook, keys=False))
        self.assertTrue(out["results"][1], "no return line in the log")
        lines = [text for _, text in self.log_lines()]
        loading = lines.index("hook: loading " + hook)
        self.assertRegex(lines[loading + 1], r"^hook: loaded at 0x[0-9A-F]+$")
        self.assertEqual(lines[loading + 2], "hook: calling shvi_core_start")
        self.assertRegex(lines[loading + 3], r"^hook: shvi_core_start returned 4711 after \d+ ms$")
        marks = self.marker_lines()
        self.assertEqual(len(marks), 1, marks)
        match = re.match(r"^shvi_core_start thread=(\d+)$", marks[0])
        self.assertIsNotNone(match, marks)
        self.assertNotEqual(int(match.group(1)), out["results"][0], "the hook must not be started on the loading thread")

    def test_entry_point_named_by_the_environment(self):
        out = self.child([["wait_log", "hook: other_entry returned", 15]],
                         env=self.hook_env(fixtures()["hook"], "other_entry"))
        self.assertTrue(out["results"][0])
        self.assert_in_log("hook: other_entry returned -3 after ")
        self.assertEqual([line.split(" ")[0] for line in self.marker_lines()], ["other_entry"])

    def test_missing_hook_file_is_logged_and_keys_still_work(self):
        missing = os.path.join(self.folder, "no_such_hook.dll")
        out = self.child([FOLLOWING, ["append", "Enter 0.100\n"], ["watch", 0.3]], env=self.hook_env(missing))
        self.assert_in_log("hook: no such file, error 2: " + missing)
        self.assert_keys_still_work(out, 1, 2)

    def test_hook_without_the_export_is_logged_and_keys_still_work(self):
        other = fixtures()["bench"]
        out = self.child([FOLLOWING, ["append", "Enter 0.100\n"], ["watch", 0.3]], env=self.hook_env(other))
        self.assert_in_log("hook: not started, no export shvi_core_start, GetProcAddress error 127")
        self.assertNotIn("hook: calling", self.log_text())
        self.assert_keys_still_work(out, 1, 2)

    def test_a_file_without_the_named_export_stays_loaded(self):
        # What a proxy from before "load only" does with "-": it finds no export of that name. The file must
        # stay in the program then, because a file that starts by itself is already at work. Only "-" alone
        # asks for load only: "-x" is a name like any other.
        selfstart = fixtures()["selfstart"]
        out = self.child([["thread_id"], ["wait_file", self.marker, "running thread=", 15],
                          ["wait_log", "hook: not started", 15], ["module_base", os.path.basename(selfstart)]],
                         env=self.hook_env(selfstart, "-x", keys=False))
        self.assertEqual(out["results"][1:3], [True, True], "the file's own thread, then the line in the log")
        hooks = self.hook_lines()
        self.assertEqual(len(hooks), 3, hooks)
        self.assertEqual(hooks[0], "hook: loading " + selfstart)
        loaded = re.match(r"^hook: loaded at 0x([0-9A-F]+)$", hooks[1])
        self.assertIsNotNone(loaded, hooks)
        self.assertEqual(hooks[2], "hook: not started, no export -x, GetProcAddress error 127")
        self.assertEqual(out["results"][3], int(loaded.group(1), 16), "the file is not loaded where the log says")
        self.assert_started_by_itself(self.marker, out["results"][0])

    def test_load_only_loads_the_file_and_calls_nothing(self):
        # The stand-in hook has the export that is called by default: with "-" even that one stays uncalled.
        hook = fixtures()["hook"]
        # The base is asked last: the worker follows the keys only after the hook's code has returned, so a
        # file that was let go again after its log line would be gone by then.
        out = self.child([FOLLOWING, ["append", "Enter 0.100\n"], ["watch", 0.3],
                          ["module_base", os.path.basename(hook)]], env=self.hook_env(hook, "-"))
        hooks = self.hook_lines()
        # Two lines and no more: no export was looked for, called or missed.
        self.assertEqual(len(hooks), 2, hooks)
        self.assertEqual(hooks[0], "hook: loading " + hook)
        loaded = re.match(r"^hook: loaded at 0x([0-9A-F]+), no start call asked$", hooks[1])
        self.assertIsNotNone(loaded, hooks)
        self.assertEqual(out["results"][3], int(loaded.group(1), 16), "the file is not loaded where the log says")
        self.assertFalse(os.path.exists(self.marker), "load only must call nothing in the file")
        self.assert_keys_still_work(out, 1, 2)

    def test_load_only_lets_a_file_start_by_itself(self):
        # As a flight file without a start function does: its own code runs when it is loaded, and the thread
        # it starts then runs on.
        selfstart = fixtures()["selfstart"]
        out = self.child([["thread_id"], ["wait_file", self.marker, "running thread=", 15],
                          ["wait_log", "no start call asked", 15]], env=self.hook_env(selfstart, "-", keys=False))
        self.assertEqual(out["results"][1:], [True, True], "the file's own thread, then the line in the log")
        hooks = self.hook_lines()
        self.assertEqual(len(hooks), 2, hooks)
        self.assertEqual(hooks[0], "hook: loading " + selfstart)
        self.assertRegex(hooks[1], r"^hook: loaded at 0x[0-9A-F]+, no start call asked$")
        self.assert_started_by_itself(self.marker, out["results"][0])

    def test_hook_file_that_is_no_dll_is_logged_and_keys_still_work(self):
        fake = os.path.join(self.folder, "text.dll")
        with open(fake, "w", encoding="ascii") as file:
            file.write("this is not a DLL\n")
        out = self.child([FOLLOWING, ["append", "Enter 0.100\n"], ["watch", 0.3]], env=self.hook_env(fake))
        self.assert_in_log("hook: not loaded, LoadLibraryExW error 193")
        self.assert_keys_still_work(out, 1, 2)

    def test_hook_that_faults_is_logged_and_the_process_lives(self):
        out = self.child([FOLLOWING, ["append", "Enter 0.100\n"], ["watch", 0.3]],
                         env=self.hook_env(fixtures()["hook"], "faulting_entry"))
        self.assertRegex(self.log_text(),
                         r"hook: faulting_entry raised exception 0xC0000005 at 0x[0-9A-F]+; the hook is not started")
        self.assert_keys_still_work(out, 1, 2)
        self.assertTrue(self.log_lines()[-1][1].startswith("detach: process exit"))

    def test_hook_first_then_the_keys(self):
        # The hook's start takes 0.7 s. A line appended meanwhile is played when the start has returned.
        out = self.child([["wait_log", "hook: calling slow_entry", 15], ["append", "Enter 0.100\n"], ["watch", 1.2]],
                         env=self.hook_env(fixtures()["hook"], "slow_entry"))
        append, changes = out["results"][1], out["results"][2]
        self.assertEqual([change["buttons"] for change in changes], [0, BUTTON_A, 0], changes)
        self.assertGreater(changes[1]["ms"] - append["ms"], 400.0, "the key was played before the hook's start returned")
        lines = [text for _, text in self.log_lines()]
        returned = [index for index, text in enumerate(lines) if text.startswith("hook: slow_entry returned 7 after ")]
        following = [index for index, text in enumerate(lines) if text.startswith("keys: following ")]
        self.assertEqual((len(returned), len(following)), (1, 1), lines)
        self.assertLess(returned[0], following[0])
        self.assertEqual([line.rsplit(" ", 1)[0] for line in self.marker_lines()], ["slow_entry begins", "slow_entry ends"])


@timing_tolerant
class Merge(ProxyCase):
    """With a real controller on index 0. No such controller can be assumed, so
    these cases use the proxy's test build (compiled with RBENCH_PROXY_TEST by
    'proxy\\build.cmd /test'), which forwards to tests\\proxy_fixtures\\fake_xinput.c
    instead of the system DLL. Everything else, the merge included, is the same code."""

    def merge_child(self, steps):
        fake = fixtures()["fake"]
        env = self.environment(extra={"RBENCH_TEST_REAL_DLL": fake})
        return self.child([["fake_load"]] + steps, dll=proxy_test_build(), env=env, plan={"fake": fake})["results"][1:]

    def test_real_dll_is_not_asked_while_no_controller_is_there(self):
        results = self.merge_child([
            FOLLOWING, ["fake_counts"],
            ["poll", 2.3, 0.008], ["fake_counts"],
            ["set_state", 100, 200], ["set_state", 100, 200], ["caps", 0], ["sample_ex"], ["fake_counts"],
        ])
        polls = results[2]
        self.assertGreater(polls, 100)
        before, after, at_end = results[1], results[3], results[8]
        # The worker asks about the empty slot once a second; the calls that poll do not reach the real DLL.
        asked = after[0] - before[0]
        self.assertTrue(1 <= asked <= 4, "the real get-state was called %d times during %d polls in 2.3 s" % (asked, polls))
        self.assertEqual((results[4], results[5]), (ERROR_SUCCESS, ERROR_SUCCESS))
        self.assertEqual(results[6]["rc"], ERROR_SUCCESS)
        self.assertEqual(results[7]["rc"], ERROR_SUCCESS)
        self.assertEqual(at_end[1:], [0, 0, 0], "vibration, capabilities and ordinal 100 must stay away from the real DLL")
        self.assert_in_log("real: no controller on index 0, the virtual controller stands alone")
        self.assert_in_log("TEST-BUILD")

    def test_virtual_buttons_and_stick_are_added_to_the_real_state(self):
        results = self.merge_child([
            FOLLOWING,
            ["fake_set", 1, BUTTON_X | BUTTON_GUIDE, 1000, -2000, 3000, -4000],
            ["wait_log", "real: a controller answers on index 0", 15],
            ["sample"], ["sample"], ["sample_ex"],                       # 3, 4, 5
            ["append", "Enter 0.400\nJ 0.400\n"], ["sleep", 0.15],
            ["sample"], ["sample_ex"],                                   # 8, 9
            ["fake_set", 1, BUTTON_X, 1000, -2000, 3000, 5000],
            ["sample"],                                                  # 11
            ["sleep", 0.45],
            ["sample"],                                                  # 13
            ["append", "K 0.300\n"], ["sleep", 0.1],
            ["sample"],                                                  # 16
            ["caps", 0], ["set_state", 111, 222], ["fake_motors"],       # 17, 18, 19
        ])

        def pad(sample):
            return (sample["rc"], sample["buttons"], sample["left_x"], sample["left_y"], sample["right_x"], sample["right_y"])

        # At rest the real state passes; the plain function hides the guide button, ordinal 100 shows it.
        self.assertEqual(pad(results[3]), (0, BUTTON_X, 1000, -2000, 3000, -4000))
        self.assertEqual(results[4]["packet"], results[3]["packet"], "same state, same packet number")
        self.assertEqual(pad(results[5]), (0, BUTTON_X | BUTTON_GUIDE, 1000, -2000, 3000, -4000))
        # Enter and J down: button A is added; the right stick's X is the key's, its Y and the left stick stay real.
        self.assertEqual(pad(results[8]), (0, BUTTON_X | BUTTON_A, 1000, -2000, -32768, -4000))
        self.assertNotEqual(results[8]["packet"], results[4]["packet"])
        self.assertEqual(pad(results[9]), (0, BUTTON_X | BUTTON_GUIDE | BUTTON_A, 1000, -2000, -32768, -4000))
        # The real controller moves while the keys are down.
        self.assertEqual(pad(results[11]), (0, BUTTON_X | BUTTON_A, 1000, -2000, -32768, 5000))
        self.assertNotEqual(results[11]["packet"], results[8]["packet"])
        # Keys up: the real state again, with the real stick value back on X.
        self.assertEqual(pad(results[13]), (0, BUTTON_X, 1000, -2000, 3000, 5000))
        self.assertNotEqual(results[13]["packet"], results[11]["packet"])
        # K holds the Y axis only.
        self.assertEqual(pad(results[16]), (0, BUTTON_X, 1000, -2000, 3000, -32768))
        # Capabilities: the real device's, with what the keys can press added.
        caps = results[17]
        self.assertEqual((caps["rc"], caps["type"], caps["sub_type"]), (0, 1, 2))
        self.assertEqual(caps["buttons"], 0x000F | BUTTON_A | BUTTON_B | BUTTON_START)
        self.assertNotEqual((caps["right_x"], caps["right_y"]), (0, 0))
        # Vibration reaches the real controller.
        self.assertEqual(results[18], ERROR_SUCCESS)
        self.assertEqual(results[19], [111, 222])

    def test_packet_number_follows_every_change_with_a_real_controller(self):
        results = self.merge_child([
            FOLLOWING,
            ["fake_set", 1, BUTTON_X, 0, 0, 0, 0], ["wait_log", "real: a controller answers on index 0", 15],
            ["append", "Enter 0.100 0.050\nL 0.100 0.100\n"], ["watch", 0.4],
            ["append", "Enter 0.100 0.050\nL 0.100 0.100\n"], ["watch", 0.4, "ex"],
        ])
        for changes in (results[4], results[6]):
            self.assert_changes(changes)
            self.assertEqual([(change["buttons"], change["right_x"]) for change in changes],
                             [(BUTTON_X, 0), (BUTTON_X | BUTTON_A, 0), (BUTTON_X | BUTTON_A, 32767),
                              (BUTTON_X, 32767), (BUTTON_X, 0)], changes)

    def test_real_controller_that_comes_and_goes(self):
        results = self.merge_child([
            FOLLOWING,
            ["sample"],                                                   # 1: virtual alone
            ["fake_set", 1, BUTTON_X, 0, 0, 0, 0], ["watch", 1.6],        # 3: found within about a second
            ["fake_set", 0, BUTTON_X, 0, 0, 0, 0], ["sample"],            # 5: gone: seen by the very next call
            ["sleep", 0.1],
            ["fake_counts"], ["poll", 0.3, 0.008], ["fake_counts"],       # 7, 9
            ["append", "Enter 0.100\n"], ["watch", 0.3],                  # 11
            ["sleep", 0.05],
        ])
        self.assertEqual((results[1]["rc"], results[1]["buttons"]), (ERROR_SUCCESS, 0))
        found = results[3]
        self.assert_changes(found)
        self.assertEqual([change["buttons"] for change in found], [0, BUTTON_X], found)
        self.assertLessEqual(found[1]["ms"] - found[0]["ms"], 1300.0, "a controller that appears is found within a second")
        self.assertEqual((results[5]["rc"], results[5]["buttons"]), (ERROR_SUCCESS, 0))
        self.assertEqual(results[5]["packet"], (found[1]["packet"] + 1) & 0xFFFFFFFF)
        self.assertLessEqual(results[9][0] - results[7][0], 1, "after the controller went, polls stay away from the real DLL")
        self.assertEqual([change["buttons"] for change in results[11]], [0, BUTTON_A, 0], results[11])
        text = self.log_text()
        self.assertLess(text.index("real: a controller answers on index 0"), text.rindex("real: no controller on index 0"))

    def test_functions_the_real_dll_lacks_report_no_controller(self):
        calls = self.merge_child([["other_calls"]])[0]
        self.assertEqual((calls["battery"], calls["keystroke"], calls["ordinal_104"]), (ERROR_DEVICE_NOT_CONNECTED,) * 3)
        self.assertEqual(calls["state_index_1"], ERROR_DEVICE_NOT_CONNECTED)


class StaticImport(ProxyCase):
    """The way the runners get the DLL: a program that imports xinput1_4.dll,
    with the proxy beside it, started as '<exe> run <game> --execute ...'."""

    def start_host(self, extra, milliseconds):
        host = os.path.join(self.folder, "host")
        os.makedirs(host)
        exe = shutil.copy(fixtures()["host"], host)
        local = shutil.copy(PROXY_DLL, host)
        env = self.environment(proxy=None, keys=False, log=False, extra=dict(extra, RBENCH_TEST_HOST_MS=str(milliseconds)))
        process = subprocess.Popen([exe, "run", "C:\\no such folder\\game.exe", "--execute", "--console", "series-x"],
                                   env=env, cwd=host, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   encoding="mbcs", errors="replace", creationflags=CREATE_NO_WINDOW)
        return process, local

    @staticmethod
    def parse(output):
        parsed = {"states": []}
        for line in output.splitlines():
            word, _, rest = line.partition(" ")
            if word == "state":
                _, result, _, buttons, right_x, right_y = rest.split(" ")
                parsed["states"].append((int(result), int(buttons, 16), int(right_x), int(right_y)))
            else:
                parsed[word] = rest
        return parsed

    def test_windows_loads_the_proxy_beside_the_exe_and_it_stays_inert(self):
        process, local = self.start_host({"RBENCH_PROXY_LOG": self.log, "RBENCH_KEYS_FILE": self.keys}, 300)
        output, errors = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0, errors)
        parsed = self.parse(output)
        self.assertEqual(os.path.normcase(parsed["module"]), os.path.normcase(local))
        state = (ctypes.c_ubyte * 16)()
        expected = ctypes.WinDLL(SYSTEM_DLL).XInputGetState(0, state)
        self.assertEqual(parsed["states"][0][0], expected, "inert: the system DLL's own answer")
        self.assertFalse(os.path.exists(self.log))

    def test_active_in_a_program_that_imports_it(self):
        marker = os.path.join(self.folder, "marker.txt")
        process, local = self.start_host({"RBENCH_PROXY": "1", "RBENCH_PROXY_LOG": self.log, "RBENCH_KEYS_FILE": self.keys,
                                          "RBENCH_HOOK_DLL": fixtures()["hook"], "RBENCH_TEST_MARKER": marker}, 2500)
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if os.path.exists(self.log):
                    with open(self.log, "rb") as file:
                        if b"keys: following" in file.read():
                            break
                time.sleep(0.02)
            with open(self.keys, "ab") as file:
                file.write(b"Enter 0.300 0.000\nJ 0.150 0.000\nL 0.150 0.150\n")
            output, errors = process.communicate(timeout=60)
        finally:
            if process.poll() is None:
                process.kill()
        self.assertEqual(process.returncode, 0, errors)
        parsed = self.parse(output)
        self.assertEqual(os.path.normcase(parsed["module"]), os.path.normcase(local))
        # What the program saw by polling every 8 ms or so.
        self.assertEqual(parsed["states"], [(0, 0, 0, 0), (0, BUTTON_A, -32768, 0), (0, BUTTON_A, 32767, 0), (0, 0, 0, 0)],
                         output)
        self.assertEqual(parsed["vibration"], "0")
        lines = [text for _, text in self.log_lines()]
        self.assertTrue(lines[0].startswith("proxy active: pid=%d exe=" % process.pid), lines[0])
        self.assertIn("host_sim.exe dll=" + local.lower() + " build=", lines[0].lower())
        text = "\n".join(lines)
        self.assertIn("xinput: first call of XInputGetState on thread %s\n" % parsed["thread"], text)
        self.assertIn("xinput: first call of XInputSetState on thread %s\n" % parsed["thread"], text)
        self.assertIn("hook: shvi_core_start returned 4711 after ", text)
        detach = re.search(r"detach: process exit; get-state calls for index 0: (\d+); key lines played: 3, skipped: 0$", text)
        self.assertIsNotNone(detach, text)
        self.assertEqual(int(detach.group(1)), int(parsed["polls"]))
        # Enter was down for 0.3 s while the program polled every 8 to 16 ms.
        seen = re.search(r"keys: up Enter \(line 1\), seen by (\d+) get-state calls", text)
        self.assertIsNotNone(seen, text)
        self.assertTrue(10 <= int(seen.group(1)) <= 60, seen.group(0))
        with open(marker, encoding="ascii") as file:
            marks = file.read()
        self.assertIn("shvi_core_start thread=", marks)
        self.assertNotIn("thread=%s\n" % parsed["thread"], marks, "the hook ran on the program's main thread")

    def test_load_only_in_a_program_that_imports_it(self):
        # The way in for a flight file without a start function: the proxy loads it, and it starts by itself.
        marker = os.path.join(self.folder, "marker.txt")
        selfstart = fixtures()["selfstart"]
        process, local = self.start_host({"RBENCH_PROXY": "1", "RBENCH_PROXY_LOG": self.log,
                                          "RBENCH_HOOK_DLL": selfstart, "RBENCH_HOOK_ENTRY": "-",
                                          "RBENCH_TEST_MARKER": marker}, 2000)
        try:
            output, errors = process.communicate(timeout=60)
        finally:
            if process.poll() is None:
                process.kill()
        self.assertEqual(process.returncode, 0, errors)
        parsed = self.parse(output)
        self.assertEqual(os.path.normcase(parsed["module"]), os.path.normcase(local))
        hooks = self.hook_lines()
        self.assertEqual(len(hooks), 2, hooks)
        self.assertEqual(hooks[0], "hook: loading " + selfstart)
        self.assertRegex(hooks[1], r"^hook: loaded at 0x[0-9A-F]+, no start call asked$")
        self.assert_started_by_itself(marker, int(parsed["thread"]))


@timing_tolerant
class Cost(ProxyCase):

    def test_worker_thread_at_rest_uses_next_to_no_processor_time(self):
        with open(self.keys, "wb") as file:
            file.write(b"")
        seconds = 5.0
        out = self.child([FOLLOWING, ["idle", seconds]])
        active = out["results"][1]
        out = self.child([["idle", seconds]], env=self.environment(proxy=None))
        inert = out["results"][0]
        REPORT.append("Processor time of a process that sleeps %.0f s: %.1f ms with the proxy following a keys file, "
                      "%.1f ms with the proxy inert" % (seconds, active * 1000.0, inert * 1000.0))
        # 500 polls in this time; one percent of one processor would be 50 ms.
        self.assertLess(active - inert, 0.050)

    def test_cost_of_a_call(self):
        fixture = fixtures()
        million = 1000000

        # 1. As in a run: the DLL that is used, the virtual controller on, index 0.
        out = self.child([FOLLOWING, ["sample"], ["bench", "proxy", 0, million, 0], ["bench", "reference", 0, million, 4.0]],
                         plan={"bench": fixture["bench"], "reference": SYSTEM_DLL})
        active, system = out["results"][2], out["results"][3]
        self.assertEqual(active["calls"], million)

        # 2. The merge with a real controller there, against a stand-in real DLL that costs almost nothing.
        env = self.environment(extra={"RBENCH_TEST_REAL_DLL": fixture["fake"]})
        out = self.child([["fake_load"], FOLLOWING, ["fake_set", 1, BUTTON_X, 0, 0, 100, 100],
                          ["wait_log", "real: a controller answers on index 0", 15],
                          ["bench", "proxy", 0, million, 0], ["bench", "reference", 0, million, 0]],
                         dll=proxy_test_build(), env=env,
                         plan={"bench": fixture["bench"], "fake": fixture["fake"], "reference": fixture["fake"]})
        merged, stand_in = out["results"][4], out["results"][5]

        # 3. Forwarding only (inert), against the same stand-in: the cost of the jump through the proxy.
        env = self.environment(proxy=None, extra={"RBENCH_TEST_REAL_DLL": fixture["fake"]})
        out = self.child([["fake_load"], ["fake_set", 1, BUTTON_X, 0, 0, 100, 100],
                          ["bench", "proxy", 0, million, 0], ["bench", "reference", 0, million, 0],
                          ["bench", "proxy", 0, million, 0], ["bench", "reference", 0, million, 0]],
                         dll=proxy_test_build(), env=env,
                         plan={"bench": fixture["bench"], "fake": fixture["fake"], "reference": fixture["fake"]})
        forward = min(out["results"][2]["ns_per_call"], out["results"][4]["ns_per_call"])
        forward_stand_in = min(out["results"][3]["ns_per_call"], out["results"][5]["ns_per_call"])

        REPORT.append("XInputGetState for index 0, nanoseconds per call, a million calls each in a native loop:")
        REPORT.append("  proxy as in a run (virtual controller on, no real controller): %9.1f ns" % active["ns_per_call"])
        REPORT.append("  system DLL called directly (%d calls):%s %9.1f ns"
                      % (system["calls"], " " * (26 - len(str(system["calls"]))), system["ns_per_call"]))
        REPORT.append("  proxy merging into a real controller (stand-in real DLL):      %9.1f ns   stand-in alone: %.1f ns"
                      % (merged["ns_per_call"], stand_in["ns_per_call"]))
        REPORT.append("  proxy forwarding only (inert, stand-in real DLL):              %9.1f ns   stand-in alone: %.1f ns"
                      % (forward, forward_stand_in))
        with open(os.path.join(self.folder, "cost.json"), "w", encoding="utf-8") as file:
            json.dump({"active": active, "system": system, "merged": merged, "stand_in": stand_in,
                       "forward_ns": forward, "forward_stand_in_ns": forward_stand_in}, file, indent=1)

        # Bounds wide enough for any PC. They catch a proxy that takes a lock or a system call on this
        # path, or that passes every poll of an empty slot on to the real DLL (tens of microseconds).
        self.assertLess(merged["ns_per_call"] - stand_in["ns_per_call"], 250.0)
        self.assertLess(forward - forward_stand_in, 50.0)
        if not system_controller_present():
            self.assertLess(active["ns_per_call"], 250.0)


if __name__ == "__main__":
    unittest.main()
