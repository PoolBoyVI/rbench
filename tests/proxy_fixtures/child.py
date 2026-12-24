# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Child process of tests/test_proxy.py.

Started as: python -I child.py <plan.json> [run] [--execute]

It loads the proxy DLL named in the plan by full path, carries out the plan's
steps in order and prints one JSON object with a result per step. Whether the
proxy becomes active is decided when the DLL is loaded, from this process's
environment and command line; that is why every test case is a process of its
own.
"""
import ctypes
import json
import os
import sys
import time

ERROR_SUCCESS = 0

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.QueryPerformanceCounter.argtypes = [ctypes.POINTER(ctypes.c_longlong)]
kernel32.QueryPerformanceFrequency.argtypes = [ctypes.POINTER(ctypes.c_longlong)]
kernel32.GetCurrentThreadId.restype = ctypes.c_uint
kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
kernel32.GetModuleHandleW.restype = ctypes.c_void_p


class State(ctypes.Structure):
    _fields_ = [
        ("packet", ctypes.c_uint),
        ("buttons", ctypes.c_ushort),
        ("left_trigger", ctypes.c_ubyte),
        ("right_trigger", ctypes.c_ubyte),
        ("left_x", ctypes.c_short),
        ("left_y", ctypes.c_short),
        ("right_x", ctypes.c_short),
        ("right_y", ctypes.c_short),
    ]


class Caps(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ubyte),
        ("sub_type", ctypes.c_ubyte),
        ("flags", ctypes.c_ushort),
        ("buttons", ctypes.c_ushort),
        ("left_trigger", ctypes.c_ubyte),
        ("right_trigger", ctypes.c_ubyte),
        ("left_x", ctypes.c_short),
        ("left_y", ctypes.c_short),
        ("right_x", ctypes.c_short),
        ("right_y", ctypes.c_short),
        ("left_motor", ctypes.c_ushort),
        ("right_motor", ctypes.c_ushort),
    ]


class Vibration(ctypes.Structure):
    _fields_ = [("left_motor", ctypes.c_ushort), ("right_motor", ctypes.c_ushort)]


def qpc():
    value = ctypes.c_longlong()
    kernel32.QueryPerformanceCounter(ctypes.byref(value))
    return value.value


def qpc_hz():
    value = ctypes.c_longlong()
    kernel32.QueryPerformanceFrequency(ctypes.byref(value))
    return value.value


class XInput:
    """The functions of an xinput1_4.dll (the proxy or the system's), typed."""

    def __init__(self, path):
        self.dll = ctypes.WinDLL(path)
        self.get_state = self.dll.XInputGetState
        self.get_state.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        self.get_state.restype = ctypes.c_uint
        self.get_state_ex = self.dll[100]
        self.get_state_ex.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        self.get_state_ex.restype = ctypes.c_uint
        self.set_state = self.dll.XInputSetState
        self.set_state.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        self.set_state.restype = ctypes.c_uint
        self.get_capabilities = self.dll.XInputGetCapabilities
        self.get_capabilities.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
        self.get_capabilities.restype = ctypes.c_uint
        self.enable = self.dll.XInputEnable
        self.enable.argtypes = [ctypes.c_int]
        self.enable.restype = None
        self.get_battery = self.dll.XInputGetBatteryInformation
        self.get_battery.argtypes = [ctypes.c_uint, ctypes.c_ubyte, ctypes.c_void_p]
        self.get_battery.restype = ctypes.c_uint
        self.get_keystroke = self.dll.XInputGetKeystroke
        self.get_keystroke.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
        self.get_keystroke.restype = ctypes.c_uint
        self.get_audio_ids = self.dll.XInputGetAudioDeviceIds
        self.get_audio_ids.argtypes = [ctypes.c_uint] + [ctypes.c_void_p] * 4
        self.get_audio_ids.restype = ctypes.c_uint

    def by_ordinal(self, ordinal, argument_count):
        function = self.dll[ordinal]
        function.argtypes = [ctypes.c_size_t] * argument_count
        function.restype = ctypes.c_uint
        return function


def state_dict(result, state):
    return {
        "rc": result,
        "packet": state.packet,
        "buttons": state.buttons,
        "left_trigger": state.left_trigger,
        "right_trigger": state.right_trigger,
        "left_x": state.left_x,
        "left_y": state.left_y,
        "right_x": state.right_x,
        "right_y": state.right_y,
    }


def compare_with_system(proxy, system):
    """The same calls made to the proxy and to the system DLL: (label, proxy's answer, system's answer)."""
    rows = []

    def both(label, call):
        rows.append([label, call(proxy), call(system)])

    def get_state(user, null=False):
        def call(x):
            state = State()
            ctypes.memset(ctypes.byref(state), 0xAA, ctypes.sizeof(state))
            result = x.get_state(user, None if null else ctypes.byref(state))
            return [result, bytes(state).hex()]
        return call

    def get_state_ex(user):
        def call(x):
            state = State()
            ctypes.memset(ctypes.byref(state), 0xAA, ctypes.sizeof(state))
            return [x.get_state_ex(user, ctypes.byref(state)), bytes(state).hex()]
        return call

    def get_capabilities(user, flags, null=False):
        def call(x):
            caps = Caps()
            ctypes.memset(ctypes.byref(caps), 0xAA, ctypes.sizeof(caps))
            result = x.get_capabilities(user, flags, None if null else ctypes.byref(caps))
            return [result, bytes(caps).hex()]
        return call

    def set_state(user, null=False):
        def call(x):
            vibration = Vibration(0, 0)
            return x.set_state(user, None if null else ctypes.byref(vibration))
        return call

    def buffer_call(name, *leading):
        def call(x):
            buffer = (ctypes.c_ubyte * 64)()
            return getattr(x, name)(*leading, ctypes.byref(buffer))
        return call

    def audio(user):
        def call(x):
            render = ctypes.create_unicode_buffer(256)
            capture = ctypes.create_unicode_buffer(256)
            render_count = ctypes.c_uint(256)
            capture_count = ctypes.c_uint(256)
            return x.get_audio_ids(user, ctypes.cast(render, ctypes.c_void_p), ctypes.addressof(render_count),
                                   ctypes.cast(capture, ctypes.c_void_p), ctypes.addressof(capture_count))
        return call

    def ordinal(number, *arguments, with_buffer=False):
        def call(x):
            buffer = (ctypes.c_ubyte * 256)()
            values = list(arguments)
            if with_buffer:
                values.append(ctypes.addressof(buffer))
            return x.by_ordinal(number, len(values))(*values)
        return call

    for user in (0, 1, 2, 3, 4, 255):
        both("XInputGetState(%d)" % user, get_state(user))
    both("XInputGetState(0, NULL)", get_state(0, null=True))
    for user in (0, 1, 4):
        both("ordinal 100 (%d)" % user, get_state_ex(user))
    for user in (0, 1, 4):
        for flags in (0, 1, 2):
            both("XInputGetCapabilities(%d, %d)" % (user, flags), get_capabilities(user, flags))
    both("XInputGetCapabilities(0, 0, NULL)", get_capabilities(0, 0, null=True))
    for user in (0, 1, 4):
        both("XInputSetState(%d)" % user, set_state(user))
    both("XInputSetState(0, NULL)", set_state(0, null=True))
    for user in (0, 4):
        both("XInputGetBatteryInformation(%d)" % user, buffer_call("get_battery", user, 0))
        both("XInputGetKeystroke(%d)" % user, buffer_call("get_keystroke", user, 0))
        both("XInputGetAudioDeviceIds(%d)" % user, audio(user))
    both("XInputEnable(1)", lambda x: x.enable(1))
    # Not called: ordinal 101 waits for the guide button, ordinal 103 switches a controller off.
    both("ordinal 102 (0)", ordinal(102, 0))
    both("ordinal 104 (0)", ordinal(104, 0, with_buffer=True))
    both("ordinal 108 (1, 0, 0)", ordinal(108, 1, 0, 0, with_buffer=True))
    both("ordinal 109 (0)", ordinal(109, 0, with_buffer=True))
    both("ordinal 109 (4)", ordinal(109, 4, with_buffer=True))
    return rows


def run(plan):
    hz = qpc_hz()
    begin = qpc()
    proxy = XInput(plan["dll"])
    system = None
    fake = None
    bench = None
    reference = None
    keys_path = plan.get("keys")
    log_path = plan.get("log")
    results = []

    def milliseconds(ticks):
        return (ticks - begin) * 1000.0 / hz

    def write_keys(mode, text):
        with open(keys_path, mode) as file:
            file.write(text.encode("utf-8"))
        return qpc()

    def watch_function(arguments):
        return proxy.get_state_ex if len(arguments) > 1 and arguments[1] == "ex" else proxy.get_state

    def watched(function):
        """What get-state returns for index 0 now, as a watch records it."""
        state = State()
        code = function(0, ctypes.addressof(state))
        stamp = qpc()
        return {"ms": milliseconds(stamp), "qpc": stamp, "rc": code, "packet": state.packet,
                "buttons": state.buttons, "right_x": state.right_x, "right_y": state.right_y,
                "left_x": state.left_x, "left_y": state.left_y}

    # A watch right after a change of the keys file records every change since just before that change: the state
    # is taken before the file is written. On a busy PC this process may begin to watch only after the proxy pressed
    # the key; the watch then still opens with the state from before the press.
    before_write = None
    steps = plan["steps"]
    for index, step in enumerate(steps):
        name, arguments = step[0], step[1:]
        result = None
        following = steps[index + 1] if index + 1 < len(steps) else None
        if name in ("append", "write", "replace") and following and following[0] == "watch":
            before_write = watched(watch_function(following[1:]))
        if name == "append":
            stamp = write_keys("ab", arguments[0])
            result = {"qpc": stamp, "ms": milliseconds(stamp)}
        elif name == "write":
            # The file written anew in place: the new text over the old from the start, then cut to its
            # length. Opening it with "wb" would first empty it, and a poll of the proxy in that moment
            # sees a shorter file instead of a rewritten one (seen on a busy PC).
            data = arguments[0].encode("utf-8")
            with open(keys_path, "r+b") as file:
                file.write(data)
                file.truncate(len(data))
            stamp = qpc()
            result = {"qpc": stamp, "ms": milliseconds(stamp)}
        elif name == "replace":
            # Another file under the same name: the old one is moved away, a new one written.
            # (Renaming a new file over the old one is refused by Windows while the proxy has
            # the old one open; see proxy\README.md.)
            os.rename(keys_path, keys_path + ".old")
            stamp = write_keys("wb", arguments[0])
            result = {"qpc": stamp, "ms": milliseconds(stamp)}
        elif name == "delete":
            os.remove(keys_path)
        elif name == "sleep":
            time.sleep(arguments[0])
        elif name == "idle":
            # Processor time of the whole process (all threads) while this thread sleeps.
            before = time.process_time()
            time.sleep(arguments[0])
            result = time.process_time() - before
        elif name == "watch":
            # Every change of what get-state returns for index 0, with its time; after a change of the keys file,
            # opened with the state from just before it (see before_write).
            function = watch_function(arguments)
            state = State()
            pointer = ctypes.addressof(state)
            changes = []
            last = None
            if before_write is not None:
                changes.append(before_write)
                last = (before_write["rc"], before_write["packet"], before_write["buttons"], before_write["right_x"],
                        before_write["right_y"])
                before_write = None
            if len(arguments) > 2 and arguments[2]:
                time.sleep(arguments[2])     # a late start, as on a busy PC (["watch", seconds, "plain", delay])
            stop = qpc() + int(arguments[0] * hz)
            while True:
                code = function(0, pointer)
                stamp = qpc()
                current = (code, state.packet, state.buttons, state.right_x, state.right_y)
                if current != last:
                    last = current
                    changes.append({"ms": milliseconds(stamp), "qpc": stamp, "rc": code, "packet": state.packet,
                                    "buttons": state.buttons, "right_x": state.right_x, "right_y": state.right_y,
                                    "left_x": state.left_x, "left_y": state.left_y})
                if stamp >= stop:
                    break
            result = changes
        elif name == "poll":
            # Calls at a fixed pace, as a runner does (every 8 ms), without recording.
            state = State()
            stop = qpc() + int(arguments[0] * hz)
            count = 0
            while qpc() < stop:
                proxy.get_state(0, ctypes.addressof(state))
                count += 1
                time.sleep(arguments[1])
            result = count
        elif name == "sample":
            state = State()
            result = state_dict(proxy.get_state(arguments[0] if arguments else 0, ctypes.addressof(state)), state)
        elif name == "sample_ex":
            state = State()
            result = state_dict(proxy.get_state_ex(0, ctypes.addressof(state)), state)
        elif name == "caps":
            caps = Caps()
            code = proxy.get_capabilities(0, arguments[0], ctypes.addressof(caps))
            result = {"rc": code}
            for field, _ in Caps._fields_:
                result[field] = getattr(caps, field)
        elif name == "set_state":
            vibration = Vibration(arguments[0], arguments[1])
            result = proxy.set_state(0, ctypes.addressof(vibration))
        elif name == "other_calls":
            # Functions the proxy only forwards, for index 0.
            buffer = (ctypes.c_ubyte * 64)()
            result = {
                "battery": proxy.get_battery(0, 0, ctypes.addressof(buffer)),
                "keystroke": proxy.get_keystroke(0, 0, ctypes.addressof(buffer)),
                "ordinal_104": proxy.by_ordinal(104, 2)(0, ctypes.addressof(buffer)),
                "state_index_1": proxy.get_state(1, ctypes.addressof(buffer)),
                "state_null": proxy.get_state(0, None),
                "caps_null": proxy.get_capabilities(0, 0, None),
                "caps_bad_flags": proxy.get_capabilities(0, 2, ctypes.addressof(buffer)),
                "set_state_null": proxy.set_state(0, None),
            }
            proxy.enable(1)
        elif name == "compare_system":
            if system is None:
                system = XInput(plan["system"])
            result = compare_with_system(proxy, system)
        elif name == "fake_load":
            fake = ctypes.CDLL(plan["fake"])
            fake.fake_set.argtypes = [ctypes.c_int, ctypes.c_uint] + [ctypes.c_int] * 4
            fake.fake_set.restype = None
        elif name == "fake_set":
            fake.fake_set(*arguments)
        elif name == "fake_counts":
            result = [fake.fake_count(which) for which in range(4)]
        elif name == "fake_motors":
            result = [fake.fake_last_motor(0), fake.fake_last_motor(1)]
        elif name in ("wait_log", "wait_file"):
            # Until the proxy's log (wait_file: the file named first) holds the text, or the time is up.
            path, text, seconds = [log_path] + arguments if name == "wait_log" else arguments
            stop = time.monotonic() + seconds
            found = False
            while not found and time.monotonic() < stop:
                try:
                    with open(path, "rb") as file:
                        found = text.encode("ascii") in file.read()
                except OSError:
                    pass
                if not found:
                    time.sleep(0.02)
            result = found
        elif name == "thread_id":
            result = kernel32.GetCurrentThreadId()
        elif name == "module_base":
            # Where the DLL of this file name is loaded in this process; 0 when it is not loaded.
            result = kernel32.GetModuleHandleW(arguments[0]) or 0
        elif name == "bench":
            if bench is None:
                bench = ctypes.CDLL(plan["bench"])
                bench.bench_get_state.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_longlong,
                                                  ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong)]
                bench.bench_get_state.restype = ctypes.c_longlong
            which, user, calls, limit_seconds = arguments
            if which == "reference":
                # The DLL the proxy forwards to, called directly.
                if reference is None:
                    reference = ctypes.WinDLL(plan["reference"])
                function = reference.XInputGetState
            else:
                function = proxy.get_state
            made = ctypes.c_longlong()
            address = ctypes.cast(function, ctypes.c_void_p)
            # One call first, so that the first-call path is not in the figure.
            bench.bench_get_state(address, user, 1, 0, ctypes.byref(made))
            ticks = bench.bench_get_state(address, user, calls, int(limit_seconds * hz), ctypes.byref(made))
            result = {"calls": made.value, "ns_per_call": ticks * 1e9 / hz / made.value}
        else:
            raise ValueError("unknown step %r" % (name,))
        results.append(result)

    exe = ctypes.create_unicode_buffer(1024)
    kernel32.GetModuleFileNameW(None, exe, 1024)
    return {"qpc_hz": hz, "begin_qpc": begin, "end_qpc": qpc(), "pid": os.getpid(), "exe": exe.value,
            "results": results}


def main():
    with open(sys.argv[1], encoding="utf-8") as file:
        plan = json.load(file)
    json.dump(run(plan), sys.stdout)
    sys.stdout.flush()


if __name__ == "__main__":
    main()
